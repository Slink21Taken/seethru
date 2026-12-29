"""
sentinel_agent/validators.py -- the writer's output is VALIDATED, never trusted.

The writer returns JSON ``{answer_md, claims:[{text, evidence_ids}], suggestions}``. Rules (any failure of a
FATAL rule rejects the answer; the loop then allows ONE repair retry and finally composes a deterministic answer):

  FATAL  (a) every cited evidence id (inline ``[E3]`` and ``claims[].evidence_ids``) exists in the ledger;
         (b) no number in the answer / claims / suggestions is absent from the ledger (briefing._numbers/_ungrounded);
         (c) the hard safety regexes pass (synthesize.check_for_safe_claims on normalised text, per-token completeness
             wording, X/10 rescaling) and the text gives no buy/sell advice or "verified" claim for unverified data;
         (d) risk scores quoted in prose equal a risk score in the ledger;
         (e) something is cited at all when there is evidence.
  SOFT   a claim without a valid id, or whose numbers are not in ITS OWN cited rows, is dropped from ``claims``
         and lowers ``confidence`` (= validating claims / submitted claims, computed here, never self-reported).
  ALWAYS HTML tags, markdown link targets and bare URLs are stripped from every string (sanitise, not reject).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import briefing as briefing_mod
import lang
from safety import clean_text
from synthesize import (SAFETY_ANSWER, asks_safety, check_for_completeness_violations, check_for_safe_claims, check_for_scale_violations,
                        check_for_token_safety_wording, count, deterministic_answer, normalize_for_check, safety_answer,
                        unsupported_owner_claims, verification_phrase)

from . import adapters, guard
from .ledger import CITE_RE, Ledger, strip_noise
from .types import FinalAnswer

MAX_CLAIMS = 8
MAX_SUGGESTIONS = 3
_CITE_GROUP = re.compile(r"\[\s*(E\d{1,3}(?:\s*[,;]\s*E\d{1,3})*)\s*\]")
_RISK_NUM = re.compile(r"\brisk(?:\s+score)?(?:\s+(?:of|is|was|at|=))?\s*:?\s*(\d{1,3})(?!\d)(?!\s*%)", re.IGNORECASE)
_OVER_100 = re.compile(r"(?<![\d.])(\d{1,3})\s*(?:/|من(?: أصل)?)\s*100\b")
_ADVICE = re.compile(
    r"\b(?:you\s+should\s+(?:buy|sell|invest|ape|hold)|i\s+(?:recommend|suggest)\s+(?:buying|selling|investing)|"
    r"(?:good|great|strong|solid)\s+buy|buy\s+now|sell\s+now|worth\s+(?:buying|investing)|go\s+long|ape\s+in|"
    r"definitely\s+(?:buy|sell))\b|" + lang.ADVICE, re.IGNORECASE)
_VERIFIED_WORD = re.compile(r"\bverified\b|" + lang.VERIFIED, re.IGNORECASE)
_AR_NOT_FULLY = re.compile(lang.NEGATION + r"\s*(?:يتم )?$")
# Claim Check wording: the writer may only call a claim true / false when code's verdict says so.
_REFUTES = re.compile(r"\b(?:not\s+true|untrue|false(?:ly)?|debunked|bogus|hoax|fabricated)\b|غير صحيح|كاذب|ملفق|خاطئ", re.I)
_NOT_CONFIRMED = re.compile(r"\b(?:not|never|cannot|can't|couldn't|could\s+not|no\s+longer)\s+(?:\w+\s+){0,2}"
                            r"(?:confirmed|confirms|accurate|proven|genuine|true)\b|لم يتم تاكيد|غير مؤكد|لا يمكن تاكيد", re.I)
_CONFIRMS = re.compile(r"\b(?:confirmed|confirms|is\s+true|are\s+true|was\s+true|holds\s+true|accurate|proven|genuine)\b|"
                       r"\bتم تاكيد|\bصحيح\b|\bمؤكد", re.I)
_VERIFIED_OK_PREFIX = re.compile(r"(?:\bun|\bnot\s+|\bpartially\s+|\bnot\s+yet\s+|\bnot\s+fully\s+|\bhas\s+not\s+been\s+|\bnot\s+been\s+)$", re.IGNORECASE)


# ------------------------------------------------------------------- results
@dataclass
class Validation:
    ok: bool
    problems: list[str] = field(default_factory=list)       # FATAL: why the answer was rejected
    final: FinalAnswer | None = None
    claims_total: int = 0
    claims_valid: int = 0
    confidence: float | None = None
    notes: list[str] = field(default_factory=list)          # non-fatal observations (dropped claims, sanitised HTML)


# ------------------------------------------------------------------- helpers
def sanitize_text(text: Any, *, limit: int = 4000) -> str:
    """Plain-markdown only: no tags, no link targets, no URLs, no control characters."""
    s = str(text or "")
    s = lang.western_digits(briefing_mod._sanitize_md(s))
    s = re.sub(r"\s?[【〔［](E\d{1,3}(?:\s*[,、;]\s*E\d{1,3})*)[】〕］]", lambda m: " [" + m.group(1).replace("、", ",") + "]", s)   # gpt-oss citation style
    # "[ E1 ][ E6 ]" and "[E1 , E6]" -> "[E1][E6]" and "[E1, E6]": one form, so that every tag becomes a button in the page
    s = _CITE_GROUP.sub(lambda m: "[" + ", ".join(re.split(r"\s*[,;]\s*", m.group(1))) + "]", s)
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)
    return s[:limit].strip()


def cited_ids(text: str) -> list[str]:
    """Every evidence id MENTIONED in ``text`` (bracketed or bare), in order of appearance."""
    seen: list[str] = []
    for m in CITE_RE.finditer(text or ""):
        if m.group(0) not in seen:
            seen.append(m.group(0))
    return seen


def _split_ids(raw: Any) -> list[str]:
    if isinstance(raw, str):
        raw = re.split(r"[\s,;]+", raw)
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        s = str(item).strip().strip("[]").upper()
        if s and s not in out:
            out.append(s)
    return out


def _risk_numbers(text: str) -> list[str]:
    nums = [m.group(1) for m in _RISK_NUM.finditer(text)] + [m.group(1) for m in _OVER_100.finditer(text)]
    return [briefing_mod._canon(n) or n for n in nums]


def _overclaims_verified(text: str, candidates: list[dict]) -> list[str]:
    """'verified' said about a token whose report has open questions, or that imitates another one (live: "a fully verified
    fake USDC"). Only 'unverified' / 'partially verified' are allowed there."""
    problems: list[str] = []

    def open_report(c: dict) -> bool:
        s = c.get("score") or {}
        return bool((s.get("data_completeness") or "none") != "complete" or (s.get("questions") or {}).get("missing")
                    or s.get("imitates") or s.get("copy_of") or s.get("impersonates"))
    low = [c for c in candidates if open_report(c)]
    if not low:
        return problems
    for sentence in re.split(r"(?<=[.!?؟])\s+|\n+", text):
        for m in _VERIFIED_WORD.finditer(sentence):
            if _VERIFIED_OK_PREFIX.search(sentence[: m.start()]) or _AR_NOT_FULLY.search(sentence[: m.start()]):
                continue
            if "جزئي" in sentence[m.end(): m.end() + 40]:          # "تم التحقق ... جزئيا" = partially verified
                continue
            for c in low:
                label = adapters.token_label(c).lstrip("$")
                if label and re.search(r"(?<![\w])\$?" + re.escape(label) + r"(?![\w])", sentence, re.IGNORECASE):
                    problems.append(f"'{label}' is called verified although not every question about it was answered")
                    break
    return problems


def safety_problems(text: str, candidates: list[dict]) -> list[str]:
    checked = normalize_for_check(text, candidates)
    probs = list(check_for_safe_claims(checked))
    probs += check_for_completeness_violations(checked, candidates)
    if candidates:
        # Whatever the data says: Seethru never vouches for a token, and never guesses who owns a wallet.
        probs += check_for_token_safety_wording(checked)
        for sentence in unsupported_owner_claims(checked, candidates)[:2]:
            probs.append(f"says who owns a wallet without a label in the evidence ('{sentence[:90]}'); write 'wallets nobody has identified'")
    probs += check_for_scale_violations(checked)
    if _ADVICE.search(checked):
        probs.append("gives buy/sell advice, which Seethru never does")
    probs += _overclaims_verified(checked, candidates)
    return probs


def _ungrounded(text: str, corpus: set[str], max_small: int) -> list[str]:
    return briefing_mod._ungrounded(strip_noise(text), corpus, max_small)


def claims_from_citations(answer_md: str) -> list[dict]:
    """When the writer sent no ``claims``: every sentence that carries ``[E#]`` markers becomes one claim."""
    claims: list[dict] = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", answer_md):
        ids = cited_ids(sentence)
        if not ids:
            continue
        text = re.sub(r"\s+", " ", _CITE_GROUP.sub("", sentence)).strip(" -*•")
        text = CITE_RE.sub("", text).strip()
        if len(text) >= 12:
            claims.append({"text": text[:300], "evidence_ids": ids})
    return claims[:MAX_CLAIMS]


# --------------------------------------------------------------- the validator
# How far back each phrase may reach, in days. Live: "17 stories in the past week", citing stories 11 and 13 days old.
_RECENCY = (
    (re.compile(r"\b(?:today|in the (?:last|past) (?:24|twenty-four) hours|tonight)\b|\bاليوم\b", re.I), 2),
    (re.compile(r"\byesterday\b|\bامس\b", re.I), 3),
    (re.compile(r"\b(?:in )?(?:the )?(?:past|last|recent) (?:few |couple of )?days\b|الايام (?:القليله )?(?:الاخيره|الماضيه)", re.I), 5),
    (re.compile(r"\b(?:this|past|last) week\b|\b(?:past|last) (?:7|seven) days\b|هذا الاسبوع|الاسبوع (?:الماضي|الاخير)", re.I), 8),
)


def recency_problems(text: str, ledger: Ledger) -> list[str]:
    """"This week" about a story that is older than that. The stories a sentence cites decide; without a citation, all of them."""
    news = {r.id: (r.data or {}).get("age_days") for r in ledger.rows if r.kind == "news_story" and (r.data or {}).get("age_days") is not None}
    if not news:
        return []
    for sentence in re.split(r"(?<=[.!?؟])\s+(?!\[)|\n+", text or ""):
        plain = lang.normalize_arabic(sentence)
        for pattern, limit in _RECENCY:
            m = pattern.search(plain)
            if not m:
                continue
            ages = [news[i] for i in cited_ids(sentence) if i in news] or list(news.values())
            if max(ages) > limit:
                return [f"says '{m.group(0)}' although a story it is about is {int(max(ages))} days old; use the dates in the evidence"]
    return []


def claim_wording_problems(text: str, claim_checks: list[dict] | None) -> list[str]:
    """With claim checks in the run: 'true / confirmed' needs a Supported verdict, 'false / fake' a Contradicted one."""
    if not claim_checks:
        return []
    verdicts = {c.get("verdict") for c in claim_checks}
    t = lang.normalize_arabic(text or "")
    probs = []
    if _REFUTES.search(t) and "contradicted" not in verdicts:
        probs.append("calls a claim false or fake, but no claim check is Contradicted; repeat the verdicts exactly")
    if _CONFIRMS.search(_NOT_CONFIRMED.sub(" ", _REFUTES.sub(" ", t))) and "supported" not in verdicts:
        probs.append("calls a claim true or confirmed, but no claim check is Supported; repeat the verdicts exactly")
    return probs


def validate_writer_output(raw: Any, ledger: Ledger, candidates: list[dict], *, claim_checks: list[dict] | None = None) -> Validation:
    if not isinstance(raw, dict):
        return Validation(False, ["the reply was not a JSON object with answer_md / claims / suggestions"])
    problems: list[str] = []
    notes: list[str] = []

    answer_raw = raw.get("answer_md")
    answer = sanitize_text(answer_raw)
    if sanitize_text(answer_raw, limit=10**6) != str(answer_raw or "").strip():
        notes.append("HTML / links / URLs were stripped from the answer")
    if not answer:
        problems.append("answer_md is empty")

    valid_ids = set(ledger.ids())
    corpus = ledger.numbers()
    max_small = max(10, len(ledger))
    all_risk = ledger.risk_scores()

    # ---- (a) evidence ids
    unknown = [i for i in cited_ids(answer) if i not in valid_ids]
    claims_in = raw.get("claims")
    if not isinstance(claims_in, list):
        claims_in = []
    claims_in = [c for c in claims_in if isinstance(c, dict)][:MAX_CLAIMS * 2]
    parsed: list[dict] = []
    for c in claims_in:
        text = sanitize_text(c.get("text"), limit=400)
        ids = _split_ids(c.get("evidence_ids"))
        unknown += [i for i in ids if i not in valid_ids and i not in unknown]
        unknown += [i for i in cited_ids(text) if i not in valid_ids and i not in unknown]
        parsed.append({"text": text, "evidence_ids": ids})
    if unknown:
        problems.append("cites evidence ids that do not exist: " + ", ".join(sorted(set(unknown))) +
                        " (valid ids: " + (", ".join(ledger.ids()) or "none") + ")")

    # ---- (b) numbers must exist in the ledger
    suggestions = _clean_suggestions(raw.get("suggestions"))
    bad_numbers = _ungrounded(answer, corpus, max_small)
    for c in parsed:
        bad_numbers += _ungrounded(c["text"], corpus, max_small)
    for s in suggestions:
        bad_numbers += _ungrounded(s, corpus, max_small)
    if bad_numbers:
        problems.append("states numbers that are not in the evidence: " + ", ".join(sorted(set(bad_numbers))[:6]))

    # ---- (c) hard safety + (d) risk-score pinning
    for label, text in [("answer", answer)] + [(f"claim {i + 1}", c["text"]) for i, c in enumerate(parsed)] + \
                       [("a suggestion", s) for s in suggestions]:
        for p in safety_problems(text, candidates) + claim_wording_problems(text, claim_checks):
            problems.append(f"{label}: {p}")
    problems += recency_problems(answer, ledger)
    for text in [answer] + [c["text"] for c in parsed]:
        wrong = [n for n in _risk_numbers(text) if all_risk and n not in all_risk]
        if wrong:
            problems.append("quotes a risk score that no token card has: " + ", ".join(sorted(set(wrong))))
            break

    # ---- (e) something must be cited
    if ledger.rows and not cited_ids(answer) and not any(c["evidence_ids"] for c in parsed):
        problems.append("cites no evidence: add [E1]-style markers and claims[].evidence_ids")

    # ---- per-claim (soft) validation -> confidence
    if not parsed:
        parsed = claims_from_citations(answer)
    kept: list[dict] = []
    for c in parsed:
        ids = [i for i in c["evidence_ids"] if i in valid_ids]
        if not c["text"] or not ids:
            continue
        own = ledger.numbers(ids)
        if _ungrounded(c["text"], own, max_small):
            continue          # the number exists elsewhere in the ledger but not in the rows this claim cites
        own_risk = ledger.risk_scores(ids)
        if own_risk and any(n not in own_risk for n in _risk_numbers(c["text"])):
            continue
        kept.append({"text": c["text"], "evidence_ids": ids})
    kept = kept[:MAX_CLAIMS]
    if len(kept) < len(parsed):
        notes.append(f"{count(len(parsed) - len(kept), 'claim was', 'claims were')} dropped: not supported by the evidence they cite")
    confidence = round(len(kept) / len(parsed), 2) if parsed else None

    if problems:
        return Validation(False, problems, None, len(parsed), len(kept), confidence, notes)
    final = FinalAnswer(answer_md=_with_facts(answer, kept), claims=kept, suggestions=suggestions)
    return Validation(True, [], final, len(parsed), len(kept), confidence, notes)


def _with_facts(answer: str, claims: list[dict]) -> str:
    """The models often write one sentence and leave the facts in ``claims``. Those have passed the same checks: show them."""
    if lang.is_arabic(answer):
        claims = [c for c in claims if lang.is_arabic(c["text"])]          # live: English points under an Arabic answer
    if len(claims) < 2 or re.search(r"(?m)^\s*(?:[-*•]|\d+\.)\s", answer) or len(answer.split()) > 70:
        return answer
    bullets = [f"- {c['text'].rstrip(' .')} " + "".join(f"[{i}]" for i in c["evidence_ids"]) for c in claims if c["text"] not in answer]
    return "\n".join([answer, "", *bullets]) if bullets else answer


# A chip is sent as the user's own message, so "Do you want more detail ...?" makes no sense there.
_ASKS_THE_USER = re.compile(r"^\s*(?:do|would|are|did|have|can|could|should|will|shall)\s+(?:you|we|i)\b|^\s*(?:want|need|interested|let me|shall)\b|"
                            r"\b(?:would you like|do you (?:want|need)|for you|if you(?:'d| would) like|i can)\b|(?:هل|ان) (?:تريد|ترغب|تود|تحب)|تريد مني", re.I)


def _clean_suggestions(raw: Any) -> list[str]:
    out: list[str] = []
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, str):
                continue
            s = sanitize_text(clean_text(item, max_len=120), limit=120)
            if s and not guard.looks_like_injection(s) and s not in out and not _ASKS_THE_USER.search(lang.normalize_arabic(s)):
                out.append(s)
    return out[:MAX_SUGGESTIONS]


# ------------------------------------------------------ code-generated sections
def verification_block(candidates: list[dict], ledger: Ledger, *, arabic: bool = False) -> str:
    """Risk score / verification label per token, copied from the cards by CODE (never from model prose)."""
    lines = []
    for c in candidates:
        score = c.get("score") or {}
        completeness = score.get("data_completeness") or "none"
        rs = score.get("risk_score")
        row = ledger.row_for_address(c.get("contract_address"))
        cite = f" [{row.id}]" if row else ""
        label = adapters.token_label(c)
        where = f" ({c['chain']})" if c.get("chain") else ""
        unscored = rs is None or (completeness == "none" and c.get("claim_type") == "contract_address")
        if arabic:
            phrase = lang.questions_ar(score)
            lines.append(f"- **{label}**{where}: " + ("بدون درجة" if unscored else f"درجة المخاطر {rs}/100 (الأعلى أخطر)") + f"؛ {phrase}.{cite}")
        elif unscored and score.get("no_market"):
            lines.append(f"- **{label}**{where}: not scored; no live market found, so there may be nowhere to sell it.{cite}")
        elif unscored:
            lines.append(f"- **{label}**{where}: not scored; no source returned data.{cite}")
        else:
            lines.append(f"- **{label}**{where}: risk score {rs}/100 (higher = riskier); {verification_phrase(score)}.{cite}")
    if not lines:
        return ""
    if arabic:
        return "**فحوص Seethru** (محسوبة بقواعد ثابتة، وليس بالذكاء الاصطناعي):\n" + "\n".join(lines)
    return "**Seethru checks** (computed by Seethru's rules, not by the AI):\n" + "\n".join(lines)


def claims_block(claim_checks: list[dict] | None, *, arabic: bool = False) -> str:
    """One line per claim with the verdict CODE set, appended under every answer that ran a claim check."""
    if not claim_checks:
        return ""
    lines = []
    for c in claim_checks:
        label = c.get("label_ar") if arabic else c.get("label")
        verdict_row = next((i for i in c.get("evidence_ids") or []), None)
        cite = f" [{verdict_row}]" if verdict_row else ""
        reason = " ".join(c.get("reasons") or [])
        lines.append(f"- **{label}**: {c.get('checked_as', '')}. {reason}{cite}")
    if arabic:
        return "**فحص الادعاءات** (الأحكام من قواعد Seethru الثابتة وليست من الذكاء الاصطناعي؛ التفاصيل بالإنجليزية):\n" + "\n".join(lines)
    return "**Claim checks** (verdicts set by Seethru's rules, not by the AI):\n" + "\n".join(lines)


_ASKS_ADVICE = re.compile(
    r"\b(?:should|shall|can|may)\s+(?:i|we)\s+(?:still\s+|now\s+)?(?:buy|sell|invest|hold|ape|short|long|get into)\b|"
    r"\b(?:is|are)\b[^?]{0,60}\b(?:a\s+)?good\s+(?:buy|investment|time to (?:buy|sell|invest))\b|\b(?:worth|safe to) (?:buy|buying|invest|investing)\b|"
    r"هل (?:اشتري|ابيع|استثمر|انصح|تنصح)|(?:شراء|بيع|استثمار)\w* الان", re.IGNORECASE)


def advice_notice(query: str, *, arabic: bool = False) -> str:
    """First line of the answer when someone asks whether to buy or sell. Written by code: headlines such as "weekly buy signal"
    must not read as Seethru's recommendation. The same for "is it safe": one fixed sentence. Empty for every other question."""
    if asks_safety(query) and not _ASKS_ADVICE.search(lang.normalize_arabic(query or "")):
        return lang.ar("safety_answer") if arabic else SAFETY_ANSWER
    if not _ASKS_ADVICE.search(lang.normalize_arabic(query or "")):
        return ""
    return ("لا يقدّم Seethru نصائح شراء أو بيع. إليك ما وجدته الفحوص والمصادر فقط.\n\n" if arabic else
            "**Seethru does not give buy or sell advice.** This is only what its checks and sources show.\n\n")


OFF_TOPIC_ANSWER = "Ask is for crypto: tokens, news and rules. Try one of these."
OFF_TOPIC_SUGGESTIONS = ["Check $BONK", "What is new in UAE crypto regulation?"]


def off_topic(*, arabic: bool = False) -> FinalAnswer:
    """What Ask is for, with two examples. No search, no model."""
    return FinalAnswer(answer_md=lang.ar("off_topic") if arabic else OFF_TOPIC_ANSWER,
                       suggestions=["افحص $BONK", "ما الجديد في تنظيم الكريبتو في الإمارات؟"] if arabic else list(OFF_TOPIC_SUGGESTIONS))


def which_token(*, arabic: bool = False) -> FinalAnswer:
    """The question is about "this token", and no token was named or remembered."""
    return FinalAnswer(answer_md=lang.ar("which_token") if arabic else "Which token do you mean? Give its contract address or its ticker, for example $BONK.",
                       suggestions=["افحص $BONK"] if arabic else ["Check $BONK"])


def safety_final(query: str, ledger: Ledger, candidates: list[dict], used_tools: list[str], *, arabic: bool = False) -> FinalAnswer:
    """"Is it safe?" about checked tokens: the fixed template, with the evidence rows it rests on. No model writes any of it."""
    def cite(c: dict) -> str:
        row = ledger.row_for_address(c.get("contract_address"))
        return f"[{row.id}]" if row else ""
    return FinalAnswer(answer_md=safety_answer(query, candidates, cite=cite),
                       suggestions=default_suggestions(candidates, used_tools, arabic=arabic))


def default_suggestions(candidates: list[dict], used_tools: list[str], *, arabic: bool = False) -> list[str]:
    out: list[str] = []
    labels = [adapters.token_label(c) for c in candidates if c.get("ticker")]
    if arabic:
        if labels and "search_news" not in used_tools:
            out.append(f"ما آخر أخبار {labels[0]}؟")
        if "uae_regulatory_search" not in used_tools:
            out.append("ما آخر أخبار تنظيم الكريبتو في الإمارات؟")
        return out[:MAX_SUGGESTIONS]
    if labels and "search_news" not in used_tools:
        out.append(f"What is the latest news on {labels[0]}?")
    if len(labels) >= 2:
        out.append(f"Show the biggest holders of {labels[0]} and {labels[1]}")
    if "uae_regulatory_search" not in used_tools:
        out.append("What is new in UAE crypto regulation?")
    return out[:MAX_SUGGESTIONS]


def compose_deterministic(query: str, ledger: Ledger, candidates: list[dict], *, reason: str, partial: bool = False,
                          used_tools: list[str] | None = None) -> FinalAnswer:
    """The model-free answer: synthesize.deterministic_answer for token cards + ledger rows for everything else."""
    parts: list[str] = []
    arabic = lang.is_arabic(query)
    if candidates:
        parts.append(deterministic_answer(query, candidates))
    others = [r for r in ledger.rows if r.kind in ("news_summary", "news_story", "market", "comparison", "ticker_match", "register", "tool_status")
              and not (r.kind == "market" and str(r.source).split("+")[0] in ("dexscreener", "geckoterminal", "birdeye"))
              # no headline that calls something safe, not even with "says": in Seethru's own answer it would read as Seethru's
              and not check_for_safe_claims(normalize_for_check(r.text, candidates))]
    if others:
        lines = [f"- {r.text} [{r.id}]" for r in others[:10]]
        parts.append(("**النتائج** (النصوص الأصلية بالإنجليزية)\n" if arabic else "**Findings**\n") + "\n".join(lines))
    if not parts and any(r.kind == "claim_verdict" for r in ledger.rows):
        parts.append("اختبر Seethru كل ادعاء مقابل مصادره المباشرة؛ الأحكام أدناه." if arabic else
                     "Seethru tested each claim against its direct sources; the verdicts are below.")
    if not parts:
        parts.append("لم يتمكن Seethru من جمع أي دليل لهذا السؤال. ألصق عنوان عقد أو اكتب رمزًا مثل $BONK، أو اسأل عن موضوع إخباري."
                     if arabic else "Seethru could not collect any evidence for that question. Paste a contract address or type a ticker "
                     "like $BONK to verify a token, or ask about a news topic.")
    claims = [{"text": r.text, "evidence_ids": [r.id]} for r in ledger.rows
              if r.kind in ("claim_verdict", "token_fact", "news_summary", "news_story", "comparison", "market", "register")][:MAX_CLAIMS]
    return FinalAnswer(answer_md="\n\n".join(parts).strip(), claims=claims,
                       suggestions=default_suggestions(candidates, used_tools or [], arabic=arabic), partial=partial, fallback=reason)
