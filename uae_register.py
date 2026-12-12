"""
uae_register.py -- "is this company licensed in Dubai?", answered from VARA's own public register.

Two official VARA pages are read: the register of licensed VASPs and the table of entities "suspected or found" to operate
without a licence. Nothing is guessed: a company is reported as listed, as named in the enforcement table, or as NOT FOUND,
and not found is explicitly not a verdict (Kraken, for example, is listed only under its legal name, Payward FZCO).

LIVE READING IS OFF BY DEFAULT (``UAE_REGISTER_LIVE=1`` turns it on). VARA's terms of use allow copying for "personal
non-commercial use" and require permission for anything else, so whoever runs a public deployment should ask VARA
(info@vara.ae) first. While it is off the tool still works: it says the licence was not checked and links the official
registers. ADGM (robots.txt excludes its API) and DFSA / CBUAE (automated requests refused) are only ever linked.

Only the rows matching the question are shown, with a link to the source page; the register itself is never republished,
and the parsed copy lives in memory for a few hours.
"""
from __future__ import annotations

import logging
import os
import re
import unicodedata
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Any

import requests

from cache import TTLCache
from safety import SafeError, clean_text, safe_error_message

log = logging.getLogger("sentinel.uae_register")

VARA_REGISTER_URL = "https://www.vara.ae/en/licenses-and-register/public-register/"
VARA_UNLICENSED_URL = "https://www.vara.ae/en/enforcement/unlicensed-vasps/"
OFFICIAL_REGISTERS = [
    {"id": "vara", "name": "VARA public register (Dubai, outside DIFC)", "url": VARA_REGISTER_URL},
    {"id": "vara_unlicensed", "name": "VARA list of unlicensed VASPs", "url": VARA_UNLICENSED_URL},
    {"id": "adgm", "name": "ADGM FSRA public register (Abu Dhabi Global Market)", "url": "https://www.adgm.com/public-registers/fsra"},
    {"id": "dfsa", "name": "DFSA public register (DIFC)", "url": "https://www.dfsa.ae/public-register/firms"},
]
_USER_AGENT = "Sentinel/1.0 (licence lookup)"
_TIMEOUT_SECONDS = 15
_MAX_BYTES = 4_000_000
_MIN_REGISTER_ROWS = 10           # fewer means the page layout changed: an outage, never "nobody is licensed"
_CACHE = TTLCache(6 * 3600, max_entries=4)


def live_enabled() -> bool:
    return os.environ.get("UAE_REGISTER_LIVE", "").strip().lower() in {"1", "true", "yes", "on"}


# ------------------------------------------------------------------- reading
class _LabelledTable(HTMLParser):
    """Rows of ``<td data-label="...">`` cells -> list of {label: text}."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[dict[str, str]] = []
        self._row: dict[str, str] | None = None
        self._label: str | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = {}
        elif tag == "td" and self._row is not None:
            self._label = dict(attrs).get("data-label")
            if self._label:
                self._row[self._label] = ""
        elif tag == "p" and self._label and self._row and self._row.get(self._label):
            self._row[self._label] += "; "

    def handle_endtag(self, tag):
        if tag == "td":
            self._label = None
        elif tag == "tr":
            if self._row:
                self.rows.append({k: clean_text(v, max_len=300) for k, v in self._row.items()})
            self._row = None

    def handle_data(self, data):
        if self._label and self._row is not None:
            self._row[self._label] += data


def parse_rows(html: str) -> list[dict[str, str]]:
    parser = _LabelledTable()
    parser.feed(html)
    return parser.rows


def _get(url: str) -> str:
    with requests.get(url, headers={"User-Agent": _USER_AGENT}, timeout=_TIMEOUT_SECONDS, stream=True) as resp:
        resp.raise_for_status()
        body = resp.raw.read(_MAX_BYTES + 1, decode_content=True)
    if len(body) > _MAX_BYTES:
        raise SafeError("register page larger than expected")
    return body.decode("utf-8", errors="replace")


def _load() -> dict[str, Any]:
    licensed = [{"name": r.get("VASP Name", ""), "reference": r.get("Reference", ""), "activities": r.get("Licensed Activities", ""),
                 "issued": r.get("Licence Issued", ""), "status": r.get("Status", "")}
                for r in parse_rows(_get(VARA_REGISTER_URL)) if r.get("VASP Name")]
    if len(licensed) < _MIN_REGISTER_ROWS:
        raise SafeError("the register page could not be read (layout changed?)")
    warned, warned_ok = [], True
    try:
        warned = [{"name": r.get("Full Name of Entity", ""), "date": r.get("Date", "")}
                  for r in parse_rows(_get(VARA_UNLICENSED_URL)) if r.get("Full Name of Entity")]
        warned_ok = bool(warned)
    except Exception as exc:  # noqa: BLE001 - the register alone is still worth answering from
        log.info("VARA enforcement list unavailable: %s", type(exc).__name__)
        warned_ok = False
    return {"licensed": licensed, "warned": warned, "warned_ok": warned_ok,
            "read_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}


# ------------------------------------------------------------------ matching
_LEGAL = {"fze", "fzco", "fz", "llc", "dmcc", "ltd", "limited", "pjsc", "inc", "plc", "co", "company", "pty", "the"}
_TOO_GENERIC = {"crypto", "digital", "first", "global", "web", "bank", "coin", "exchange", "virtual", "virtual assets", "middle east", "dubai", "uae"}
# Brands whose licence is held by a differently named legal entity.
_BRAND_TO_ENTITY = {"kraken": "payward", "gate io": "gate technology", "gate": "gate technology"}


def _tokens(name: str) -> list[str]:
    t = unicodedata.normalize("NFKD", name.lower())
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    t = re.sub(r"\b(?:[a-z]\.){2,}[a-z]?", lambda m: m.group(0).replace(".", ""), t)      # L.L.C. -> llc
    words = re.findall(r"[a-z0-9]+", t)
    core = [w for w in words if w not in _LEGAL]
    return core or words


def _names_of(entry: str) -> list[list[str]]:
    """The legal name, every name in brackets or quotes, and each side of "A and B"."""
    inner = re.findall(r"[(\"“]([^()\"“”]{2,60})[)\"”]", entry)
    outer = re.sub(r"\([^()]*\)", " ", entry)
    names = [*re.split(r"\s+and\s+", outer, flags=re.IGNORECASE), *(re.sub(r"^(?:together|trading as)\s+", "", x, flags=re.IGNORECASE) for x in inner)]
    return [tok for tok in (_tokens(n) for n in names) if tok]


def matches(query: str, entry: str) -> bool:
    """The query is the beginning of one of the entry's names, whole words only ("bit" does not match "BitGo")."""
    q = _tokens(query)
    if not q or " ".join(q) in _TOO_GENERIC or len("".join(q)) < 3:
        return False
    return any(name[: len(q)] == q for name in _names_of(entry))


def lookup(company: str) -> dict[str, Any]:
    """
    {"company", "status": "listed" | "warned" | "not_found" | "not_checked" | "unavailable", "licensed": [...], "warned": [...],
     "read_at", "warned_ok", "detail"}. Never raises. "warned" wins over "listed" only in wording: both lists are returned.
    """
    company = clean_text(company, max_len=80)
    base: dict[str, Any] = {"company": company, "licensed": [], "warned": [], "read_at": None, "warned_ok": False, "detail": ""}
    if not live_enabled():
        return {**base, "status": "not_checked", "detail": "live register reading is switched off on this server"}
    try:
        data = _CACHE.get_or_compute("vara", _load)
    except Exception as exc:  # noqa: BLE001
        log.info("VARA register unavailable: %s", type(exc).__name__)
        return {**base, "status": "unavailable", "detail": safe_error_message(exc)}
    terms = [company]
    entity = _BRAND_TO_ENTITY.get(" ".join(_tokens(company)))
    if entity:
        terms.append(entity)
    licensed = [r for r in data["licensed"] if any(matches(t, r["name"]) for t in terms)]
    warned = [r for r in data["warned"] if any(matches(t, r["name"]) for t in terms)]
    return {**base, "status": "warned" if warned else "listed" if licensed else "not_found", "licensed": licensed[:4],
            "warned": warned[:4], "read_at": data["read_at"], "warned_ok": data["warned_ok"]}


# ------------------------------------------------------- company names in a question
_NAME = r"([A-Z0-9][\w.&'-]*(?:\s+[A-Z][\w.&'-]*){0,3})"
_LICENCE_WORDS = r"(?:licen[cs]ed?|licen[cs]es|regulated|authori[sz]ed|registered|approved|allowed|legal)"
_COMPANY_PATTERNS = [
    re.compile(rf"\b(?i:is|are|does|do|did|has|was|if|that|whether)\s+{_NAME}\s+(?i:(?:\w+\s+){{0,4}}{_LICENCE_WORDS})\b"),
    re.compile(rf"{_NAME}\s+(?:مرخص|مسجل|معتمد)"),
    re.compile(rf"\b(?i:{_LICENCE_WORDS})\s+(?i:status\s+)?(?i:of|for)\s+{_NAME}"),
]
_NOT_COMPANIES = {"VARA", "ADGM", "DFSA", "CBUAE", "FSRA", "DIFC", "UAE", "DUBAI", "CRYPTO", "BITCOIN", "IT", "THIS", "THERE"}


def companies_in(question: str) -> list[str]:
    """Company names asked about in a licence question ("Is Binance licensed by VARA?" -> ["Binance"])."""
    out: list[str] = []
    for pattern in _COMPANY_PATTERNS:
        for m in pattern.finditer(question or ""):
            name = m.group(1).strip(" .?'")
            if name.upper() not in _NOT_COMPANIES and name not in out:
                out.append(name)
    return out[:3]
