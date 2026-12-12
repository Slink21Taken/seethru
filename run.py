"""
The real background pipeline, wired end to end:

    Telegram (Telethon, live push)
        -> passes_prefilter()         (cheap regex, no LLM)
        -> buffered batch queue       (time-windowed, like worker_cli.py)
        -> extract_batch()            (Groq, with key rotation + backoff)
        -> WarmStore.save_batch()     (SQLite, dedup on source+timestamp)

One process. Run this instead of tg_collector.py once you're ready to
actually persist data instead of just watching it print.

Required in .env:
  TELEGRAM_API_ID=...
  TELEGRAM_API_HASH=...

Fill in GROQ_API_KEYS below (same as worker_cli.py) and CHANNEL_USERNAMES
(same as telegram_collector.py).
"""

from __future__ import annotations

import asyncio
import os
import random
import sys
import time
from dataclasses import dataclass

from dotenv import load_dotenv
from telethon import TelegramClient, events
from groq import Groq, RateLimitError, APIStatusError

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "extraction"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "store"))

from extract import RawMessage, Extraction, extract_batch
from warm_store import WarmStore

load_dotenv()

# ---------------------------------------------------------------------------
# PLACEHOLDERS -- fill these in
# ---------------------------------------------------------------------------
# Groq keys come from the environment (.env), never from source:
#   GROQ_API_KEYS="k1,k2,k3"  (rotation pool)  or the single GROQ_API_KEY.
GROQ_API_KEYS = [k.strip() for k in os.environ.get("GROQ_API_KEYS", os.environ.get("GROQ_API_KEY", "")).split(",")
                 if k.strip()]

CHANNEL_USERNAMES = [
    "PlaysbyGod",
    "manifestingriches",
    "batman_gem",
    "icospeaksnews",
    "ieopools",
    "DeFimillion",
    "DEXTOOLSPUMPS",
    "cryptonews_official",
    "cointelegraph",
    "MemeCoin_Whale_Pumps",
    "cryptoclubpump",
    "CryptoRankNews",
]
# ---------------------------------------------------------------------------

TELEGRAM_API_ID = os.environ.get("TELEGRAM_API_ID")
TELEGRAM_API_HASH = os.environ.get("TELEGRAM_API_HASH")
SESSION_NAME = os.environ.get("TELEGRAM_SESSION_NAME", "sentinel_collector")
DB_PATH = os.environ.get("WARM_STORE_DB", "sentinel.db")

BATCH_WINDOW_SECONDS = 15
MAX_BATCH_SIZE = 15
MAX_RETRIES_PER_BATCH = 4
BASE_BACKOFF_SECONDS = 2.0

# At current channel volume (~10 msgs/day across all channels) the
# prefilter isn't saving meaningful Groq cost, and it adds a real risk
# of silently dropping something relevant before extraction even sees
# it. Off for now -- every message gets sent straight to extraction.
# Flip back to True if/when channel volume or count grows enough that
# call volume actually matters again.
USE_PREFILTER = False

# reuse the tuned prefilter from telegram_collector.py
sys.path.insert(0, os.path.dirname(__file__))
from tg_collector import passes_prefilter  # noqa: E402


def _looks_like_placeholder(keys: list[str]) -> bool:
    return (not keys) or any(k.startswith("gsk_PLACEHOLDER") for k in keys)


@dataclass
class KeyPool:
    keys: list[str]
    _index: int = 0

    def __post_init__(self):
        self.clients = [Groq(api_key=k) for k in self.keys]

    def next_client(self) -> tuple[int, Groq]:
        client = self.clients[self._index]
        idx = self._index
        self._index = (self._index + 1) % len(self.clients)
        return idx, client


class Pipeline:
    def __init__(self, key_pool: KeyPool, store: WarmStore):
        self.key_pool = key_pool
        self.store = store
        self.queue: asyncio.Queue[RawMessage] = asyncio.Queue()

    async def enqueue(self, msg: RawMessage):
        await self.queue.put(msg)

    async def run_worker(self):
        while True:
            batch = await self._collect_batch()
            if batch:
                await self._process_batch(batch)
            else:
                await asyncio.sleep(0.5)

    async def _collect_batch(self) -> list[RawMessage]:
        batch: list[RawMessage] = []
        deadline = time.monotonic() + BATCH_WINDOW_SECONDS
        try:
            first = await asyncio.wait_for(self.queue.get(), timeout=BATCH_WINDOW_SECONDS)
            batch.append(first)
        except asyncio.TimeoutError:
            return batch

        while len(batch) < MAX_BATCH_SIZE:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                msg = await asyncio.wait_for(self.queue.get(), timeout=remaining)
                batch.append(msg)
            except asyncio.TimeoutError:
                break
        return batch

    async def _process_batch(self, batch: list[RawMessage]):
        print(f"[pipeline] processing batch of {len(batch)} message(s)...")
        attempt = 0
        last_error: Exception | None = None

        while attempt < MAX_RETRIES_PER_BATCH:
            key_idx, client = self.key_pool.next_client()
            try:
                results: list[Extraction] = await asyncio.to_thread(
                    extract_batch, batch, client
                )
                saved_ids = self.store.save_batch(batch, results)
                new_count = sum(1 for i in saved_ids if i is not None)
                dup_count = len(saved_ids) - new_count
                relevant_count = sum(1 for r in results if r.is_relevant and not r.extraction_failed)
                print(
                    f"[pipeline] stored {new_count} new row(s) "
                    f"({dup_count} duplicate(s) skipped), "
                    f"{relevant_count} marked relevant"
                )
                for msg, ext in zip(batch, results):
                    if ext.is_relevant and not ext.extraction_failed:
                        print(f"    -> [{ext.claim_type}] {ext.ticker or ''} {ext.summary}")
                return
            except RateLimitError:
                backoff = BASE_BACKOFF_SECONDS * (2 ** attempt) + random.uniform(0, 1)
                print(
                    f"[pipeline] key[{key_idx}] rate-limited, "
                    f"backing off {backoff:.1f}s, rotating key..."
                )
                await asyncio.sleep(backoff)
                attempt += 1
            except APIStatusError as e:
                last_error = e
                print(f"[pipeline] key[{key_idx}] API error: {e}. Rotating and retrying...")
                attempt += 1
                await asyncio.sleep(1.0)
            except Exception as e:
                last_error = e
                print(f"[pipeline] unexpected error: {e}")
                attempt += 1
                await asyncio.sleep(1.0)

        print(
            f"[pipeline] batch FAILED after {MAX_RETRIES_PER_BATCH} attempts. "
            f"Last error: {last_error}. Dropping batch (not retried further)."
        )


async def main():
    if _looks_like_placeholder(GROQ_API_KEYS):
        print("⚠️  Fill in real GROQ_API_KEYS in run_pipeline.py before running.")
        sys.exit(1)
    if not TELEGRAM_API_ID or not TELEGRAM_API_HASH:
        print("⚠️  Missing TELEGRAM_API_ID / TELEGRAM_API_HASH in .env")
        sys.exit(1)

    key_pool = KeyPool(GROQ_API_KEYS)
    store = WarmStore(DB_PATH)
    pipeline = Pipeline(key_pool, store)

    client = TelegramClient(SESSION_NAME, int(TELEGRAM_API_ID), TELEGRAM_API_HASH)

    @client.on(events.NewMessage(chats=CHANNEL_USERNAMES))
    async def handler(event):
        text = event.raw_text or ""
        chat = await event.get_chat()
        source_name = getattr(chat, "username", None) or getattr(chat, "title", "unknown")

        if USE_PREFILTER and not passes_prefilter(text):
            return  # silent -- printing every filtered msg gets noisy over a day-long run

        if not text or not text.strip():
            return  # still skip genuinely empty messages (pure photo/sticker posts, etc.)

        raw_msg = RawMessage(
            source=f"telegram:{source_name}",
            timestamp=str(event.date),
            text=text,
        )
        print(f"[collected] ({raw_msg.source}) \"{text[:60]}\"")
        await pipeline.enqueue(raw_msg)

    worker_task = asyncio.create_task(pipeline.run_worker())

    print(f"Listening on: {', '.join(CHANNEL_USERNAMES)}")
    print(f"Writing to: {DB_PATH}")
    print("Press Ctrl+C to stop.\n")

    await client.start()
    try:
        await client.run_until_disconnected()
    finally:
        worker_task.cancel()


if __name__ == "__main__":
    asyncio.run(main())
