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
    "\nThe user wrote in Arabic: write every sentence of your answer, its bullets and the text of every claim in clear Modern Standard Arabic. Keep tickers, contract "
    "addresses, citation markers and JSON keys exactly as they are, and write all numbers with Western digits (0-9) exactly as "
    "in the evidence. Never call a token آمن, مضمون or خالي من المخاطر.\n"
    "Terms: write VARA, ADGM, DFSA, FSRA, CBUAE and SCA in Latin letters, never transliterated or translated. stablecoin = عملة مستقرة "
    "(plural العملات المستقرة), licence = ترخيص, so \"stablecoin licence\" = ترخيص العملات المستقرة. liquidity = السيولة, holders = الحاملون, "
    "mint = سكّ, freeze = تجميد. Do not list the search terms that were used."
)

# Wrong renderings seen live ("VARA stablecoin licence" became رخصة الاستقرار, "stability licence"; ADGM became أدجيم) -> the right one.
_GLOSSARY = (
    (re.compile(r"(?:رخص|تراخيص|ترخيص)(?:ة|ات)? (?:ال)?استقرار"), "ترخيص العملات المستقرة"),
    (re.compile(r"(?:ال)?عمل(?:ة|ات) (?:ال)?استقرار"), "العملات المستقرة"),
    (re.compile(r"(?<![\u0600-\u06ff])(?:أ|ا|إ)د ?جي ?(?:إ|ا|أ)?م(?![\u0600-\u06ff])"), "ADGM"),
    (re.compile(r"(?<![\u0600-\u06ff])(?:فارا|ڤارا)(?![\u0600-\u06ff])"), "VARA"),
)


def fix_terms(text: str) -> str:
    """Put the glossary's terms back where the model translated or transliterated them."""
    for wrong, right in _GLOSSARY:
        text = wrong.sub(right, text)
    return text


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
    "none": "لم يُعد أي مصدر بيانات",
    "partial": "بعض الفحوص لم تُعد بيانات",
    "safety_answer": "**لا يصدر Seethru حكمًا على أمان أي عملة.** الدرجة تعدّ إشارات التحذير التي وجدتها الفحوص. إنها ليست حكمًا "
                     "على الأمان، والدرجة المنخفضة لا تستبعد الخسارة.\n\n",
    "off_topic": "هذه الصفحة مخصّصة للكريبتو: العملات والأخبار والقواعد التنظيمية. جرّب مثلًا «افحص $BONK» أو «ما الجديد في قواعد VARA؟».",
    "which_token": "أي عملة تقصد؟ اكتب عنوان العقد أو الرمز، مثل $BONK.",
    "cut_short": "انتهى الوقت أو الحد المسموح قبل إكمال كل عمليات البحث.",
    "rejected": "لم تطابق إجابة الذكاء الاصطناعي الأدلة، لذلك كُتبت هذه الإجابة بالقواعد مباشرة من الأدلة.",
    "no_model": "ملخّص الذكاء الاصطناعي غير متاح، لذلك كُتبت هذه الإجابة بالقواعد مباشرة من الأدلة.",
    "safety_note": "\n\n> ملاحظة من Seethru: درجة المخاطر أو نتيجة التحقق ليست ضمانًا. يعرض Seethru ما وجدته فحوصه فقط.",
    "greeting": "مرحبًا، أنا Seethru. ألصق عنوان عقد عملة (Solana أو إحدى شبكات EVM) أو اكتب رمزًا مثل $BONK وسأفحصه مقابل "
                "بيانات السوق والبلوكتشين، أو اسألني عن خبر في عالم الكريبتو وسأقارنه بين وسائل الإعلام. أوضح لك ما تم التحقق "
                "منه وما تعذّر فحصه، ولا أصدر أي ضمان بشأن أي عملة.",
}


def ar(key: str) -> str:
    return _AR[key]


def questions_ar(score: dict) -> str:
    """How many of the report's questions were answered, in Arabic."""
    q = score.get("questions")
    if (score.get("data_completeness") or "none") == "none":
        return ar("none")
    return f"أُجيب عن {q['answered']} من {q['total']} أسئلة" if q else ar("partial")
