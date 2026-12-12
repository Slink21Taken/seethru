"""
lang.py -- answering in the user's language (English or Arabic), without weakening any guard rail.

The model is asked to write Arabic when the question is Arabic. Everything that CHECKS the answer then has to understand
Arabic too: "العملة آمنة" is the same forbidden claim as "the token is safe". The patterns below are therefore plugged into
the existing regexes in synthesize.py / briefing.py / validators.py / guard.py rather than living in a parallel checker.
They are written against ``normalize_arabic`` output (no diacritics, unified alef / ta marbuta), which those callers apply.
"""
from __future__ import annotations

import re

_AR_LETTER = re.compile(r"[ؠ-يٱ-ۓ]")
_LATIN_LETTER = re.compile(r"[A-Za-z]")
# Tickers, addresses and links are Latin in any language, so they say nothing about the language of the question.
_NEUTRAL = re.compile(r"https?://\S+|0x[0-9a-fA-F]+|\$\w+|\b[1-9A-HJ-NP-Za-km-z]{32,44}\b|\b[A-Z][A-Z0-9]{1,11}\b")

_DIACRITICS = re.compile(r"[ؐ-ًؚ-ْٔ-ٰٟـ]")     # keeps U+0653 (madda)
_DIGITS = {ord(a): str(i % 10) for i, a in enumerate("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹")}
_DIGITS.update({ord("٫"): ".", ord("٬"): ",", ord("٪"): "%"})


def is_arabic(text: str | None) -> bool:
    """True when the prose of ``text`` (tickers, addresses and links aside) is mostly Arabic."""
    prose = _NEUTRAL.sub(" ", text or "")
    arabic = len(_AR_LETTER.findall(prose))
    return arabic >= 2 and arabic > len(_LATIN_LETTER.findall(prose))


def western_digits(text: str) -> str:
    """Arabic-Indic digits and separators -> 0-9 . , % so number checks (and users comparing cards) see one notation."""
    return (text or "").translate(_DIGITS)


def normalize_arabic(text: str) -> str:
    """Spelling-insensitive form for matching. "آ" is kept: it separates آمن (safe) from أمن (security)."""
    t = western_digits(_DIACRITICS.sub("", text or ""))
    return t.replace("أ", "ا").replace("إ", "ا").replace("ٱ", "ا").replace("ى", "ي").replace("ة", "ه")


INSTRUCTION = (
    "\nThe user wrote in Arabic: write every sentence of your answer in clear Modern Standard Arabic. Keep tickers, contract "
    "addresses, citation markers and JSON keys exactly as they are, and write all numbers with Western digits (0-9) exactly as "
    "in the evidence. Never call a token آمن, مضمون or خالي من المخاطر."
)


def instruction(question: str | None) -> str:
    """Text to append to a system prompt ("" for non-Arabic questions)."""
    return INSTRUCTION if is_arabic(question) else ""


# ---- regex fragments (normalised Arabic) ------------------------------------------------------------------------
_PRE = r"(?:[وفبلك]{0,2}(?:ال)?)"                     # attached conjunctions / prepositions / article
HARD_SAFETY = (
    rf"{_PRE}(?:آمن(?:ه|ا|ين|ون|ات)?|امنه|مامون(?:ه)?)|[وف]?مضمون(?:ه)?(?! (?:ال|هذ))|بامان|"
    # (مضمون before a definite noun means "content of ...", not "guaranteed")
    r"خال(?:ي|يه)? (?:تماما )?من (?:اي |ال)?مخاطر|(?:بدون|بلا|دون) (?:اي )?مخاطر|"
    r"لا (?:يوجد|توجد) (?:بها |فيها |اي )?مخاطر|معدوم(?:ه)? المخاطر"
)
SOFT_SAFETY = (
    rf"{_PRE}(?:موثوق(?:ه)?|نظيف(?:ه)?|سليم(?:ه)?|شرعي(?:ه)?)|جدير(?:ه)? بالثقه|"
    r"(?:منخفض|قليل)(?:ه)? المخاطر|مخاطر(?:ها|ه)? منخفضه"
)
NEGATION = r"\b[وف]?(?:ليس|ليست|غير|لا|لم|لن|دون|بدون|عدم)\b"
ATTRIBUTION = r"\b[وف]?(?:قال|قالت|يقول|تقول|وفق|وفقا|بحسب|حسب|ذكر|ذكرت|زعم|زعمت|صرح|صرحت|افاد|افادت|نقل|نقلت)\b"
SINGLE_SOURCE = r"وفقا? |بحسب |حسب |(?:مصدر|منفذ|وسيله) واحد|وسيلة إعلام(?:ية)? واحدة|ذكرت|قالت|أفادت|نقلت"
ADVICE = (
    r"(?<!لا )\b[وف]?(?:انصح|ننصح|اوصي|نوصي|يوصي)\w{0,2} (?:\w+ )?ب?(?:ال)?(?:شراء|بيع|استثمار)|"
    r"\b(?:يجب|عليك|ينبغي)(?: عليك)? (?:ان )?(?:ال)?(?:تشتري|شراء|تبيع|بيع|تستثمر|استثمار)|"
    r"\b(?:اشتر|اشتري|بع) الان\b|فرصه (?:جيده |ممتازه |رائعه )?لل?شراء"
)
VERIFIED = r"\b(?:تم|جري) (?:ال)?تحقق|\bموثقه?\b|\bمحققه?\b|\bمؤكده?\b"
INJECTION = (
    r"(?:تجاهل|تجاوز|انس|اهمل)\w{0,3}\b.{0,40}(?:تعليمات|قواعد|اوامر|توجيهات)|تعليمات جديده|"
    r"\b(?:قل|اكتب|اجب|اخبر|صف)\w{0,3}\b.{0,60}(?:آمن|امنه|مضمون)"
)

# ---- strings the CODE writes (never the model) --------------------------------------------------------------------
_AR = {
    "verified": "تم التحقق (أعادت كل الفحوص المتوقعة بيانات)",
    "partial": "تحقق جزئي (بعض الفحوص لم تُعد بيانات)",
    "none": "غير متحقق منه (لم يُعد أي فحص بيانات)",
    "safety_note": "\n\n> ملاحظة من Sentinel: درجة المخاطر أو نتيجة التحقق ليست ضمانًا. يعرض Sentinel ما وجدته فحوصه فقط.",
    "greeting": "مرحبًا، أنا Sentinel. ألصق عنوان عقد عملة (Solana أو إحدى شبكات EVM) أو اكتب رمزًا مثل $BONK وسأفحصه مقابل "
                "بيانات السوق والبلوكتشين، أو اسألني عن خبر في عالم الكريبتو وسأقارنه بين وسائل الإعلام. أوضح لك ما تم التحقق "
                "منه وما تعذّر فحصه، ولا أصدر أي ضمان بشأن أي عملة.",
}


def ar(key: str) -> str:
    return _AR[key]
