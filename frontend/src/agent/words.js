// The words around an answer, in the language of the answer: headings, badges and buttons.
// Tickers, outlet names and headlines stay as they are.

const EN = {
  dir: 'ltr',
  answer: 'Answer',
  byAi: 'Written by AI from the evidence below. It cannot change a score.',
  byCode: 'Written by code from the checks, without AI.',
  matched: (n, of) => `${n} of ${of} statements match the evidence`,
  matchedHelp: 'What does this mean?',
  matchedWhy: 'Code compared every statement with the evidence it cites. This shows that the answer follows its sources, not that the sources are right.',
  newsOnly: 'The evidence is news reports only. No contract or market was checked.',
  noEvidence: 'no evidence cited',
  statements: (n) => (n === 1 ? 'The statement and its evidence' : `The ${n} statements and their evidence`),
  next: 'Ask next',
  evidence: 'Evidence',
  evidenceHint: 'Everything the answer may cite',
  citedBy: (n) => (n === 1 ? 'cited once' : `cited ${n} times`),
  open: 'Open source',
  stories: (n, outlets) => `${n} ${n === 1 ? 'story' : 'stories'} from ${outlets} ${outlets === 1 ? 'outlet' : 'outlets'}`,
  moreStories: (n) => `Show all ${n} stories`,
  fewerStories: 'Show fewer stories',
  how: 'How this was checked',
  live: 'Checking',
  showSteps: 'Show steps',
  hideSteps: 'Hide steps',
  line: ({ steps, seconds }) => `${steps} ${steps === 1 ? 'step' : 'steps'}${seconds == null ? '' : ` in ${seconds.toFixed(1)} s`}`,
  partial: 'Some checks are missing',
  partialWhy: 'There was no time left for every check, so this answer covers only what is listed below.',
  cached: (age) => `This question was answered ${age ? `${age} ago` : 'a moment ago'}. Nothing was checked again.`,
  didYouMean: 'Did you mean',
  claims: 'Claim check',
  claimed: 'Claimed:',
  claimsNote: 'Fixed rules set each verdict from direct sources. “Reported” means that news carries it, not that it is proven.',
  claimTypes: {
    exchange_listing: 'Exchange listing',
    liquidity_locked: 'Liquidity lock',
    ownership_renounced: 'Ownership',
    sellable: 'Can it be sold',
    news_event: 'News',
    uae_licence: 'VARA licence',
  },
}

const AR = {
  dir: 'rtl',
  answer: 'الإجابة',
  byAi: 'كتبها الذكاء الاصطناعي من الأدلة أدناه، ولا يمكنه تغيير أي درجة.',
  byCode: 'كُتبت بقواعد برمجية من نتائج الفحص، دون ذكاء اصطناعي.',
  matched: (n, of) => `عبارات تطابق الأدلة: ${n} من ${of}`,
  matchedHelp: 'ماذا يعني هذا؟',
  matchedWhy: 'قارن البرنامج كل عبارة بالدليل الذي تستند إليه. هذا يعني أن الإجابة تتبع مصادرها، لا أن المصادر صحيحة.',
  newsOnly: 'الأدلة أخبار منشورة فقط، ولم يُفحص أي عقد أو سوق.',
  noEvidence: 'بلا دليل',
  statements: (n) => `العبارات وأدلتها (${n})`,
  next: 'أسئلة تالية',
  evidence: 'الأدلة',
  evidenceHint: 'كل ما يمكن للإجابة الاستناد إليه',
  citedBy: (n) => `عدد مرات الاستشهاد: ${n}`,
  open: 'فتح المصدر',
  stories: (n, outlets) => `الأخبار: ${n}، المؤسسات الإعلامية: ${outlets}`,
  moreStories: (n) => `عرض كل الأخبار (${n})`,
  fewerStories: 'عرض أخبار أقل',
  how: 'كيف جرى الفحص',
  live: 'جارٍ الفحص',
  showSteps: 'عرض الخطوات',
  hideSteps: 'إخفاء الخطوات',
  line: ({ steps, seconds }) => `الخطوات: ${steps}${seconds == null ? '' : `، خلال ${seconds.toFixed(1)} ثانية`}`,
  partial: 'بعض الفحوص ناقصة',
  partialWhy: 'لم يتسع الوقت لكل الفحوص، لذلك تغطي هذه الإجابة ما هو مذكور أدناه فقط.',
  cached: () => 'أُجيب عن هذا السؤال قبل قليل، ولم يُعَد الفحص.',
  didYouMean: 'هل تقصد',
  claims: 'فحص الادعاءات',
  claimed: 'الادعاء:',
  claimsNote: 'تحدد قواعد ثابتة كل نتيجة من مصادر مباشرة. «متداول في الأخبار» لا يعني أنه مثبت.',
  claimTypes: {
    exchange_listing: 'الإدراج في منصة',
    liquidity_locked: 'قفل السيولة',
    ownership_renounced: 'ملكية العقد',
    sellable: 'إمكانية البيع',
    news_event: 'خبر',
    uae_licence: 'ترخيص VARA',
  },
}

/** True when the prose of a text (tickers, addresses and links aside) is mostly Arabic, as in lang.py. */
export function isArabic(text) {
  const t = String(text ?? '').replace(/https?:\/\/\S+|0x[0-9a-fA-F]+|\$\w+|\b[A-Z][A-Z0-9]{1,11}\b/g, ' ')
  const arabic = (t.match(/[ؠ-يٱ-ۓ]/g) || []).length
  return arabic >= 2 && arabic > (t.match(/[A-Za-z]/g) || []).length
}

export const wordsFor = (question) => (isArabic(question) ? AR : EN)
