"""
Warm store -- SQLite persistence layer between the background collector
and the on-demand retrieval step.

Flow this plugs into:
    collector -> prefilter -> extract_batch() -> THIS MODULE -> (later) retrieval

One row per message: raw text + its extraction, flattened into a single
table since there's no real need for a join at this volume/stage.

Usage:
    from warm_store import WarmStore

    store = WarmStore("sentinel.db")   # creates file + schema if missing
    store.save(raw_msg, extraction)
    store.save_batch(list_of_raw_msgs, list_of_extractions)

    rows = store.query_relevant(hours=24, claim_type="contract_address")
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from extract import RawMessage, Extraction

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    source              TEXT    NOT NULL,
    message_timestamp   TEXT    NOT NULL,   -- when the message was posted (from source)
    ingested_at         TEXT    NOT NULL,   -- when WE wrote this row (UTC, for retention/debug)
    raw_text            TEXT    NOT NULL,
    is_relevant         INTEGER NOT NULL,   -- 0/1
    claim_type          TEXT,
    ticker              TEXT,
    contract_address    TEXT,
    chain               TEXT,
    confidence          REAL,
    summary             TEXT,
    extraction_failed   INTEGER NOT NULL DEFAULT 0,
    UNIQUE(source, message_timestamp)
);

CREATE INDEX IF NOT EXISTS idx_messages_relevant_time
    ON messages (is_relevant, ingested_at);

CREATE INDEX IF NOT EXISTS idx_messages_claim_type
    ON messages (claim_type);

CREATE INDEX IF NOT EXISTS idx_messages_contract_address
    ON messages (contract_address);
"""


@dataclass
class StoredMessage:
    id: int
    source: str
    message_timestamp: str
    ingested_at: str
    raw_text: str
    is_relevant: bool
    claim_type: str | None
    ticker: str | None
    contract_address: str | None
    chain: str | None
    confidence: float | None
    summary: str | None
    extraction_failed: bool


class WarmStore:
    def __init__(self, db_path: str = "sentinel.db"):
        self.db_path = db_path
        self._init_schema()

    def _init_schema(self):
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def save(self, raw_msg: RawMessage, extraction: Extraction) -> int | None:
        """
        Persist one (RawMessage, Extraction) pair. Returns the new row id,
        or None if this (source, message_timestamp) pair was already
        stored -- duplicates are silently skipped, not errors, since a
        restarted collector re-delivering the same message is expected.
        """
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO messages (
                    source, message_timestamp, ingested_at, raw_text,
                    is_relevant, claim_type, ticker, contract_address,
                    chain, confidence, summary, extraction_failed
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    raw_msg.source,
                    raw_msg.timestamp,
                    datetime.now(timezone.utc).isoformat(),
                    raw_msg.text,
                    int(extraction.is_relevant),
                    extraction.claim_type,
                    extraction.ticker,
                    extraction.contract_address,
                    extraction.chain,
                    extraction.confidence,
                    extraction.summary,
                    int(extraction.extraction_failed),
                ),
            )
            return cur.lastrowid if cur.rowcount > 0 else None

    def save_batch(self, raw_msgs: list[RawMessage], extractions: list[Extraction]) -> list[int]:
        """
        Persist a matched batch. Assumes raw_msgs[i] corresponds to
        extractions[i] -- same assumption extract_batch() already
        guarantees via message_index validation, so this is safe to
        call directly with its output.
        """
        if len(raw_msgs) != len(extractions):
            raise ValueError(
                f"save_batch: length mismatch, {len(raw_msgs)} messages "
                f"vs {len(extractions)} extractions"
            )
        return [self.save(m, e) for m, e in zip(raw_msgs, extractions)]

    def query_relevant(
        self,
        hours: int = 24,
        claim_type: str | None = None,
        chain: str | None = None,
        min_confidence: float | None = None,
        limit: int = 15,
    ) -> list[StoredMessage]:
        """
        The function Step 1 (retrieval) calls. Only returns rows where
        is_relevant=1 and extraction_failed=0 -- noise and failed
        parses never surface here.
        """
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()

        conditions = ["is_relevant = 1", "extraction_failed = 0", "ingested_at >= ?"]
        params: list = [cutoff]

        if claim_type:
            conditions.append("claim_type = ?")
            params.append(claim_type)
        if chain:
            conditions.append("chain = ?")
            params.append(chain)
        if min_confidence is not None:
            conditions.append("confidence >= ?")
            params.append(min_confidence)

        query = f"""
            SELECT * FROM messages
            WHERE {' AND '.join(conditions)}
            ORDER BY ingested_at DESC
            LIMIT ?
        """
        params.append(limit)

        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()

        return [self._row_to_stored(r) for r in rows]

    def latest_ingested_at(self) -> datetime | None:
        """
        Timestamp of the newest row of ANY kind (UTC), or None when the table
        is empty / the DB cannot be read. Opened read-only (mode=ro) so this
        health probe can never write to or lock the collector's database.
        Used by app.py to tell "channel feed is offline / stale" apart from
        "no matching news".
        """
        try:
            conn = sqlite3.connect(f"file:{Path(self.db_path).resolve()}?mode=ro", uri=True, timeout=2.0)
        except sqlite3.Error:
            return None
        try:
            row = conn.execute("SELECT MAX(ingested_at) FROM messages").fetchone()
        except sqlite3.Error:
            return None
        finally:
            conn.close()
        if not row or not row[0]:
            return None
        try:
            ts = datetime.fromisoformat(row[0])
        except ValueError:
            return None
        return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)

    def count_pending_review(self) -> int:
        """How many rows failed extraction and might be worth a retry/inspection."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) as c FROM messages WHERE extraction_failed = 1"
            ).fetchone()
            return row["c"]

    @staticmethod
    def _row_to_stored(row: sqlite3.Row) -> StoredMessage:
        return StoredMessage(
            id=row["id"],
            source=row["source"],
            message_timestamp=row["message_timestamp"],
            ingested_at=row["ingested_at"],
            raw_text=row["raw_text"],
            is_relevant=bool(row["is_relevant"]),
            claim_type=row["claim_type"],
            ticker=row["ticker"],
            contract_address=row["contract_address"],
            chain=row["chain"],
            confidence=row["confidence"],
            summary=row["summary"],
            extraction_failed=bool(row["extraction_failed"]),
        )
