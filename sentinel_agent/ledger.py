"""
sentinel_agent/ledger.py -- the evidence ledger of ONE agent run.

Tools build evidence rows with provisional ids ("@1", "@2", ...) and write them into their observation as
``<<@1>>``. ``Ledger.commit`` assigns the run-local ids (E1, E2, ...) in call order and rewrites the
observation, so a tool never needs to know how many rows came before it and rows from concurrent tool
calls cannot collide.

The ledger also owns the number index the validators check the writer's answer against.
"""
from __future__ import annotations

import dataclasses
import re
from typing import Any, Iterable

import briefing as briefing_mod
from .types import Evidence, ToolOutcome

_PLACEHOLDER = re.compile(r"<<(@\d+)>>")
CITE_RE = re.compile(r"\bE\d{1,3}\b")
_CITATION_STRIP = re.compile(r"\[\s*E\d{1,3}(?:\s*,\s*E\d{1,3})*\s*\]|\bE\d{1,3}\b")


_ADDRESS = re.compile(
    r"\b0x[0-9a-fA-F]{2,}(?:\.{3}[0-9a-fA-F]{2,})?|\b[1-9A-HJ-NP-Za-km-z]{32,44}\b|\b[A-Za-z0-9]{3,8}\.\.\.[A-Za-z0-9]{3,8}\b")


def strip_noise(text: str) -> str:
    """Remove what is not a numeric FACT before number extraction: evidence-id tokens (E12) and addresses (their digits)."""
    return _ADDRESS.sub(" ", _CITATION_STRIP.sub(" ", text or ""))


def numbers_in(text: str) -> set[str]:
    """Canonical numbers written in ``text`` (evidence ids, [n] markers and addresses excluded)."""
    return {c for c, _ in briefing_mod._numbers(strip_noise(text))}


def _number_variants(value: float) -> set[str]:
    out = set()
    canon = briefing_mod._canon
    for v in (value, round(value, 0), round(value, 1), round(value, 2)):
        c = canon(repr(float(v)))
        if c:
            out.add(c)
    mag = abs(value)
    for scale in (1e3, 1e6, 1e9, 1e12):
        if mag >= scale:
            for nd in (0, 1, 2):
                c = canon(repr(round(value / scale, nd)))
                if c:
                    out.add(c)
    return out


def numbers_in_data(data: Any) -> set[str]:
    out: set[str] = set()
    if isinstance(data, bool) or data is None:
        return out
    if isinstance(data, (int, float)):
        return _number_variants(float(data))
    if isinstance(data, str):
        if len(data) > 20 and " " not in data:      # an address / hash / URL: its digits are not facts
            return out
        out |= numbers_in(data)
        try:
            out |= _number_variants(float(data))
        except ValueError:
            pass
        return out
    if isinstance(data, dict):
        for v in data.values():
            out |= numbers_in_data(v)
    elif isinstance(data, (list, tuple, set)):
        for v in data:
            out |= numbers_in_data(v)
    return out


def evidence_numbers(row: Evidence) -> set[str]:
    return numbers_in(row.text) | numbers_in_data(row.data) | numbers_in(row.source)


class Ledger:
    def __init__(self) -> None:
        self.rows: list[Evidence] = []
        self._by_id: dict[str, Evidence] = {}

    def __len__(self) -> int:
        return len(self.rows)

    def ids(self) -> list[str]:
        return [r.id for r in self.rows]

    def get(self, evidence_id: str) -> Evidence | None:
        return self._by_id.get(evidence_id)

    def commit(self, outcome: ToolOutcome) -> list[str]:
        """Assign final ids to the outcome's rows (in place) and rewrite ``<<@n>>`` placeholders in its observation."""
        mapping: dict[str, str] = {}
        for row in outcome.evidence:
            new_id = f"E{len(self.rows) + 1}"
            mapping[row.id] = new_id
            committed = dataclasses.replace(row, id=new_id)
            self.rows.append(committed)
            self._by_id[new_id] = committed
        outcome.evidence = [self._by_id[v] for v in mapping.values()]
        outcome.observation = _PLACEHOLDER.sub(
            lambda m: f"[{mapping[m.group(1)]}]" if m.group(1) in mapping else "", outcome.observation or "")
        return list(mapping.values())

    def add(self, row: Evidence) -> str:
        """Add a row that already has its final id (used by the fallback path and tests)."""
        self.rows.append(row)
        self._by_id[row.id] = row
        return row.id

    def numbers(self, ids: Iterable[str] | None = None) -> set[str]:
        rows = self.rows if ids is None else [self._by_id[i] for i in ids if i in self._by_id]
        out: set[str] = set()
        for row in rows:
            out |= evidence_numbers(row)
        return out

    def risk_scores(self, ids: Iterable[str] | None = None) -> set[str]:
        rows = self.rows if ids is None else [self._by_id[i] for i in ids if i in self._by_id]
        out = set()
        for row in rows:
            rs = (row.data or {}).get("risk_score")
            if isinstance(rs, (int, float)) and not isinstance(rs, bool):
                out.add(briefing_mod._canon(str(rs)) or str(rs))
        return out

    def row_for_address(self, address: str | None) -> Evidence | None:
        """The token-verification row of a scored candidate (matched on the contract address)."""
        if not address:
            return None
        for row in self.rows:
            if row.kind == "token_fact" and str((row.data or {}).get("address") or "").lower() == address.lower() \
                    and "verification" in (row.data or {}):
                return row
        return None

    def ledger_text(self) -> str:
        """The compact listing the writer sees (one line per row)."""
        return "\n".join(f"{r.id} [{r.kind}] {r.text}" for r in self.rows)
