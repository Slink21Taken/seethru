"""Data-driven source registry for the Seethru news engine.

Every entry was probed live (2026-12-06) from the deployment machine.  Dead /
blocked sources are kept in the registry as ``enabled=False`` with the reason,
so ``list_sources()`` documents what was tried.  Public RSS / JSON only; no
paywall bypass; generic User-Agent.

URL templates for query-driven sources contain ``{q}`` (already URL-encoded by
the caller) and optionally ``{days}``; the user query is never used anywhere
else in a URL.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    kind: str                      # rss | api | search
    region: str                    # global | uae | mena | community
    url: str
    category: str | None = None    # category prior
    enabled: bool = True
    disabled_reason: str | None = None
    parser: str = "rss"            # rss | gnews | bing | gdelt | hn | lemmy | llama_hacks | fng | cg_price | cg_trending | paprika
    gate: str | None = None        # relevance gate: crypto | macro | policy | None
    query: bool = False            # query-driven: needs {q}; fetched only when a query is given
    priority: int = 2              # 3 = primary / major, 2 = established, 1 = minor, 0 = community
    crypto: bool = True            # crypto-specific outlet (weak coin names trusted)
    domain: str | None = None      # outlet domain, used to map aggregator hits to this outlet
    timeout: float = 6.0
    max_items: int = 60
    max_bytes: int = 2_600_000
    slow: bool = False             # never blocks the global deadline; result lands in cache
    role: str = "articles"         # articles | market
    note: str = ""
    trusted_search: bool = False   # search engine did the relevance matching (bypass title filter for phrase queries)


def _rss(id, name, url, domain, *, region="global", cat=None, pr=2, gate=None, crypto=True, **kw) -> Source:
    return Source(id=id, name=name, kind="rss", region=region, url=url, category=cat, parser="rss", gate=gate,
                  priority=pr, crypto=crypto, domain=domain, **kw)


def _dead(id, name, url, reason, *, region="global", kind="rss", parser="rss", domain=None) -> Source:
    return Source(id=id, name=name, kind=kind, region=region, url=url, enabled=False, disabled_reason=reason,
                  parser=parser, domain=domain)


_GN = "https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"
_GN_AE = "https://news.google.com/rss/search?q={q}&hl=en-AE&gl=AE&ceid=AE:en"


def _gn(id, name, q, *, region="global", cat=None, ae=False, pr=1, note="", domain=None, gate=None) -> Source:
    """Fixed Google News RSS search (q is pre-encoded)."""
    base = _GN_AE if ae else _GN
    return Source(id=id, name=name, kind="search", region=region, url=base.replace("{q}", q), category=cat,
                  parser="gnews", priority=pr, crypto=False, domain=domain, trusted_search=True, note=note, gate=gate)


_SITE_Q = "%28crypto+OR+bitcoin+OR+%22digital+assets%22+OR+VARA+OR+blockchain%29+site%3A{d}+when%3A7d"

SOURCES: list[Source] = [
    # ---------------------------------------------------------------- (a) global crypto outlets
    _rss("cointelegraph", "Cointelegraph", "https://cointelegraph.com/rss", "cointelegraph.com", pr=3),
    _rss("coindesk", "CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss", "coindesk.com", pr=3,
         note="429 seen at baseline; 200 now with a plain UA. Host-level 429 back-off is honoured."),
    _rss("theblock", "The Block", "https://www.theblock.co/rss.xml", "theblock.co", pr=3),
    _rss("decrypt", "Decrypt", "https://decrypt.co/feed", "decrypt.co", pr=3,
         note="TLS handshake hangs from the probe machine (timeouts); kept enabled, fails fast (3 s connect)."),
    _rss("bitcoinmagazine", "Bitcoin Magazine", "https://bitcoinmagazine.com/.rss/full/", "bitcoinmagazine.com"),
    _rss("cryptoslate", "CryptoSlate", "https://cryptoslate.com/feed/", "cryptoslate.com",
         note="Occasional 429 when probed repeatedly."),
    _rss("bitcoinist", "Bitcoinist", "https://bitcoinist.com/feed/", "bitcoinist.com"),
    _rss("newsbtc", "NewsBTC", "https://www.newsbtc.com/feed/", "newsbtc.com"),
    _rss("utoday", "U.Today", "https://u.today/rss", "u.today"),
    _rss("beincrypto", "BeInCrypto", "https://beincrypto.com/feed/", "beincrypto.com"),
    _rss("defiant", "The Defiant", "https://thedefiant.io/api/feed", "thedefiant.io", cat="defi", pr=3),
    _rss("dlnews", "DL News", "https://www.dlnews.com/arc/outboundfeeds/rss/", "dlnews.com", pr=3),
    _rss("cryptonews", "Cryptonews", "https://cryptonews.com/news/feed/", "cryptonews.com"),
    _rss("ambcrypto", "AMBCrypto", "https://ambcrypto.com/feed/", "ambcrypto.com"),
    _rss("cryptobriefing", "Crypto Briefing", "https://cryptobriefing.com/feed/", "cryptobriefing.com"),
    _rss("protos", "Protos", "https://protos.com/feed/", "protos.com", pr=3),
    _rss("dailyhodl", "The Daily Hodl", "https://dailyhodl.com/feed/", "dailyhodl.com"),
    _rss("bitcoincom", "Bitcoin.com News", "https://news.bitcoin.com/feed/", "news.bitcoin.com"),
    _rss("coinjournal", "CoinJournal", "https://coinjournal.net/feed/", "coinjournal.net"),
    _rss("zycrypto", "ZyCrypto", "https://zycrypto.com/feed/", "zycrypto.com", pr=1),
    _rss("cryptonewsnet", "crypto.news", "https://crypto.news/feed/", "crypto.news"),
    _rss("finbold", "Finbold", "https://finbold.com/feed/", "finbold.com"),
    _rss("coinspeaker", "Coinspeaker", "https://www.coinspeaker.com/feed/", "coinspeaker.com"),
    _rss("cryptopolitan", "Cryptopolitan", "https://www.cryptopolitan.com/feed/", "cryptopolitan.com", pr=1),
    _rss("cryptonomist", "The Cryptonomist", "https://en.cryptonomist.ch/feed/", "cryptonomist.ch", pr=1),
    _rss("bankless", "Bankless", "https://www.bankless.com/rss/feed", "bankless.com", cat="defi"),
    _rss("unchained", "Unchained", "https://unchainedcrypto.com/feed/", "unchainedcrypto.com", pr=3),
    _rss("nftevening", "NFT Evening", "https://nftevening.com/feed/", "nftevening.com", cat="nft", pr=1,
         max_bytes=1_500_000),
    _rss("chainalysis", "Chainalysis Blog", "https://www.chainalysis.com/blog/feed/", "chainalysis.com", cat="security"),
    _rss("ethereum_blog", "Ethereum Foundation Blog", "https://blog.ethereum.org/feed.xml", "blog.ethereum.org", cat="tech", pr=3,
         max_bytes=1_200_000),
    _rss("fxstreet_crypto", "FXStreet Crypto", "https://www.fxstreet.com/rss/crypto", "fxstreet.com", cat="markets"),
    _rss("investing_crypto", "Investing.com Crypto", "https://www.investing.com/rss/news_301.rss", "investing.com", cat="markets"),
    _rss("ft_crypto", "Financial Times", "https://www.ft.com/cryptofinance?format=rss", "ft.com", pr=3, gate="crypto",
         crypto=True, note="Headline + standfirst only (paywalled body is not fetched)."),
    _rss("guardian_crypto", "The Guardian", "https://www.theguardian.com/technology/cryptocurrencies/rss", "theguardian.com", pr=3),
    # ---- mainstream business, gated to crypto / macro items
    _rss("cnbc_top", "CNBC", "https://www.cnbc.com/id/100003114/device/rss/rss.html", "cnbc.com", pr=3, gate="macro", crypto=False),
    _rss("cnbc_finance", "CNBC Finance", "https://www.cnbc.com/id/10000664/device/rss/rss.html", "cnbc.com", pr=3, gate="macro", crypto=False),
    _rss("wsj_markets", "The Wall Street Journal", "https://feeds.content.dowjones.io/public/rss/RSSMarketsMain", "wsj.com", pr=3, gate="macro", crypto=False),
    _rss("marketwatch", "MarketWatch", "https://feeds.content.dowjones.io/public/rss/mw_topstories", "marketwatch.com", pr=3, gate="macro", crypto=False),
    _rss("bbc_business", "BBC News", "https://feeds.bbci.co.uk/news/business/rss.xml", "bbc.com", pr=3, gate="macro", crypto=False),
    _rss("nyt_business", "The New York Times", "https://rss.nytimes.com/services/xml/rss/nyt/Business.xml", "nytimes.com", pr=3, gate="macro", crypto=False),

    # ---------------------------------------------------------------- (b) UAE / MENA
    _rss("gulfnews", "Gulf News", "https://gulfnews.com/stories.rss", "gulfnews.com", region="uae", gate="crypto", crypto=False, pr=2),
    _rss("thenational", "The National", "https://www.thenationalnews.com/arc/outboundfeeds/rss/?outputType=xml", "thenationalnews.com",
         region="uae", gate="crypto", crypto=False, pr=3),
    _rss("arabnews", "Arab News", "https://www.arabnews.com/rss.xml", "arabnews.com", region="mena", gate="crypto", crypto=False),
    _rss("forbes_me", "Forbes Middle East", "https://www.forbesmiddleeast.com/feed", "forbesmiddleeast.com", region="mena",
         gate="crypto", crypto=False, max_bytes=3_000_000, timeout=8.0, max_items=40),
    _rss("aljazeera", "Al Jazeera", "https://www.aljazeera.com/xml/rss/all.xml", "aljazeera.com", region="mena", gate="macro", crypto=False, pr=3),
    _rss("wamda", "Wamda", "https://www.wamda.com/feed", "wamda.com", region="mena", gate="crypto", crypto=False, pr=1),
    _rss("fintechnews_me", "Fintech News Middle East", "https://fintechnews.ae/feed/", "fintechnews.ae", region="uae", gate="crypto", crypto=False, pr=1),
    # Direct feeds found on 2026-12-29 (Khaleej Times serves its sections as RSS). They keep UAE coverage alive while Google News
    # refuses requests; all of them allow the path in robots.txt and answer Seethru's own User-Agent.
    _rss("khaleejtimes", "Khaleej Times", "https://www.khaleejtimes.com/api/v1/collections/business.rss", "khaleejtimes.com",
         region="uae", gate="crypto", crypto=False, pr=3),
    _rss("khaleejtimes_uae", "Khaleej Times (UAE)", "https://www.khaleejtimes.com/api/v1/collections/uae.rss", "khaleejtimes.com",
         region="uae", gate="crypto", crypto=False, pr=3),
    _rss("gulfbusiness", "Gulf Business", "https://gulfbusiness.com/feed/", "gulfbusiness.com", region="uae", gate="crypto", crypto=False),
    _rss("gulftoday", "Gulf Today", "https://www.gulftoday.ae/rssFeed/0/", "gulftoday.ae", region="uae", gate="crypto", crypto=False),
    _rss("economyme", "Economy Middle East", "https://economymiddleeast.com/feed/", "economymiddleeast.com", region="uae", gate="crypto", crypto=False),
    _rss("unlockmedia", "Unlock Media", "https://www.unlock-bc.com/feed/", "unlock-bc.com", region="uae", pr=2),
    # Outlets without a usable RSS feed: reached through Google News `site:` searches
    _gn("gulf_outlets_gn", "Khaleej Times, Zawya, Arabian Business, WAM, AGBI, Gulf Business (via Google News)",
        "%28crypto+OR+bitcoin+OR+%22digital+assets%22+OR+VARA+OR+blockchain%29+%28site%3Akhaleejtimes.com+OR+site%3Azawya.com+OR+site%3Aarabianbusiness.com"
        "+OR+site%3Awam.ae+OR+site%3Aagbi.com+OR+site%3Agulfbusiness.com%29+when%3A14d",
        region="uae", ae=True, pr=2,
        note="Zawya and WAM have no feed; Arabian Business and AGBI refuse Seethru's User-Agent. One combined Google News search covers them, "
             "and adds older items of Khaleej Times and Gulf Business; each hit is credited to its real outlet."),
    # UAE regulation topic searches (Google News, AE edition)
    # Three searches instead of five: every call to Google counts towards the limit that took all UAE feeds down together.
    _gn("gn_vara", "Google News: Dubai VARA and crypto licences", "Dubai+crypto+%28VARA+OR+license+OR+licence%29+when%3A14d", region="uae", ae=True, cat="uae",
        gate="crypto"),
    _gn("gn_uae_reg", "Google News: UAE crypto regulation", "UAE+crypto+regulation+when%3A14d", region="uae", ae=True, cat="uae", gate="crypto"),
    _gn("gn_adgm", "Google News: Abu Dhabi ADGM and the digital dirham", "%28ADGM+digital+assets%29+OR+%28CBUAE+digital+dirham%29+when%3A14d",
        region="uae", ae=True, cat="uae", gate="crypto"),      # without it: hedge funds and office rents

    # ---------------------------------------------------------------- (c) regulators / macro (primary sources)
    _rss("sec_press", "SEC Press Releases", "https://www.sec.gov/news/pressreleases.rss", "sec.gov", cat="regulation", pr=3, gate="crypto", crypto=False),
    _rss("sec_litigation", "SEC Litigation Releases", "https://www.sec.gov/enforcement-litigation/litigation-releases/rss", "sec.gov", cat="regulation", pr=3, gate="crypto", crypto=False),
    _rss("cftc", "CFTC Press Releases", "https://www.cftc.gov/RSS/RSSGP/rssgp.xml", "cftc.gov", cat="regulation", pr=3, gate="crypto", crypto=False),
    _rss("fed_press", "Federal Reserve", "https://www.federalreserve.gov/feeds/press_all.xml", "federalreserve.gov", cat="macro", pr=3, gate="policy", crypto=False),
    _rss("ecb_press", "European Central Bank", "https://www.ecb.europa.eu/rss/press.xml", "ecb.europa.eu", cat="macro", pr=3, gate="policy", crypto=False),
    _rss("boe", "Bank of England", "https://www.bankofengland.co.uk/rss/news", "bankofengland.co.uk", cat="macro", pr=3, gate="policy", crypto=False),
    _rss("fca", "UK FCA", "https://www.fca.org.uk/news/rss.xml", "fca.org.uk", cat="regulation", pr=3, gate="crypto", crypto=False),
    _rss("fsb", "Financial Stability Board", "https://www.fsb.org/feed/", "fsb.org", cat="regulation", pr=3, gate="policy", crypto=False),
    _rss("doj", "US Dept. of Justice", "https://www.justice.gov/news/rss?type=press_release&m=1", "justice.gov", cat="regulation", pr=3, gate="crypto", crypto=False),
    _rss("sfc_hk", "Hong Kong SFC", "https://www.sfc.hk/en/RSS-Feeds/Press-releases", "sfc.hk", cat="regulation", pr=3, gate="crypto", crypto=False),
    _rss("whitehouse", "The White House", "https://www.whitehouse.gov/presidential-actions/feed/", "whitehouse.gov", cat="regulation", pr=3, gate="crypto", crypto=False),

    # ---------------------------------------------------------------- (d) community
    Source("hn_crypto", "Hacker News", "api", "community",
           "https://hn.algolia.com/api/v1/search_by_date?query=crypto&tags=story&hitsPerPage=40&numericFilters=points%3E2",
           parser="hn", priority=0, crypto=False, domain="news.ycombinator.com"),
    Source("lemmy_crypto", "Lemmy", "api", "community",
           "https://lemmy.world/api/v3/post/list?community_name=cryptocurrency&sort=New&limit=30",
           parser="lemmy", priority=0, crypto=True, domain="lemmy.world"),
    Source("llama_hacks", "DefiLlama Hacks", "api", "global", "https://api.llama.fi/hacks", category="security",
           parser="llama_hacks", priority=2, crypto=True, domain="defillama.com", max_bytes=3_000_000, max_items=25,
           note="Structured exploit database; recent incidents only."),

    # ---------------------------------------------------------------- (e) query-driven search / aggregators
    Source("gn_query", "Google News, your topic", "search", "global",
           "https://news.google.com/rss/search?q={q}+when%3A{days}d&hl=en-US&gl=US&ceid=US:en",
           parser="gnews", query=True, priority=1, crypto=False, trusted_search=True),
    Source("gn_query_ae", "Google News UAE, your topic", "search", "uae",
           "https://news.google.com/rss/search?q={q}+when%3A{days}d&hl=en-AE&gl=AE&ceid=AE:en",
           parser="gnews", query=True, priority=1, crypto=False, trusted_search=True),
    Source("bing_query", "Bing News, your topic", "search", "global",
           "https://www.bing.com/news/search?q={q}&format=rss", parser="bing", query=True, priority=1, crypto=False,
           trusted_search=True, max_items=30),
    Source("gdelt_query", "GDELT, your topic", "search", "global",
           "https://api.gdeltproject.org/api/v2/doc/doc?query={q}%20sourcelang%3Aenglish&mode=artlist&format=json&maxrecords=40&timespan={days}d&sort=datedesc",
           parser="gdelt", query=True, priority=1, crypto=False, timeout=20.0, slow=True,
           note="Slow (10-13 s) and limited to 1 request / 5 s; runs in the background and lands in the cache for the next call."),
    Source("hn_search", "Hacker News, your topic", "search", "community",
           "https://hn.algolia.com/api/v1/search_by_date?query={q}&tags=story&hitsPerPage=25", parser="hn", query=True,
           priority=0, crypto=False, domain="news.ycombinator.com", timeout=4.0),
    Source("lemmy_search", "Lemmy, your topic", "search", "community",
           "https://lemmy.world/api/v3/search?q={q}&type_=Posts&sort=New&limit=20", parser="lemmy", query=True,
           priority=0, crypto=False, domain="lemmy.world", timeout=4.0, note="Flaky: frequent read timeouts."),

    # ---------------------------------------------------------------- global fixed Google News searches
    _gn("gn_crypto", "Google News: cryptocurrency", "cryptocurrency+when%3A2d"),
    _gn("gn_bitcoin", "Google News: bitcoin", "bitcoin+when%3A2d"),
    _gn("gn_eth_sol", "Google News: ethereum / solana / XRP", "ethereum+OR+solana+OR+XRP+when%3A2d"),
    _gn("gn_regulation", "Google News: crypto regulation", "crypto+regulation+OR+stablecoin+OR+%22SEC%22+when%3A3d", cat="regulation"),
    _gn("gn_hacks", "Google News: crypto hacks", "crypto+hack+OR+exploit+OR+stolen+when%3A3d", cat="security"),
    _gn("wires_gn", "Reuters, Bloomberg, Forbes (via Google News)",
        "%28crypto+OR+bitcoin%29+%28site%3Areuters.com+OR+site%3Abloomberg.com+OR+site%3Aforbes.com%29+when%3A3d", pr=3,
        note="No public RSS for these outlets; combined site: search. Headlines only (paywalled bodies are never fetched)."),

    # ---------------------------------------------------------------- (f) market data
    Source("fear_greed", "alternative.me Fear & Greed", "api", "global", "https://api.alternative.me/fng/?limit=1",
           parser="fng", role="market", timeout=5.0),
    Source("coingecko_price", "CoinGecko prices", "api", "global",
           "https://api.coingecko.com/api/v3/simple/price?ids=bitcoin,ethereum,solana&vs_currencies=usd&include_24hr_change=true",
           parser="cg_price", role="market", timeout=5.0),
    Source("coingecko_trending", "CoinGecko trending", "api", "global", "https://api.coingecko.com/api/v3/search/trending",
           parser="cg_trending", role="market", timeout=5.0, max_bytes=800_000),
    Source("coinpaprika_price", "CoinPaprika prices (fallback)", "api", "global", "https://api.coinpaprika.com/v1/tickers?limit=20",
           parser="paprika", role="market", timeout=5.0, note="Only used if CoinGecko prices fail."),

    # ---------------------------------------------------------------- probed & disabled (reason recorded)
    _dead("cryptopotato", "CryptoPotato", "https://cryptopotato.com/feed/", "HTTP 403 (bot-blocked)", domain="cryptopotato.com"),
    _dead("coingape", "CoinGape", "https://coingape.com/feed/", "TLS connection reset from this network", domain="coingape.com"),
    _dead("blockworks", "Blockworks", "https://blockworks.co/feed", "Feed frozen: newest item is ~11 months old", domain="blockworks.co"),
    _dead("cryptoglobe", "CryptoGlobe", "https://www.cryptoglobe.com/latest/rss", "HTTP 429 on first request", domain="cryptoglobe.com"),
    _dead("cryptodaily", "Crypto Daily", "https://cryptodaily.io/feed", "Stale feed (35 days) and ~6 s response", domain="cryptodaily.io"),
    _dead("nftnow", "NFT Now", "https://nftnow.com/feed/", "Stale feed (>1 year)", domain="nftnow.com"),
    _dead("thecryptobasic", "The Crypto Basic", "https://thecryptobasic.com/feed/", "Returns HTML, not RSS", domain="thecryptobasic.com"),
    _dead("rekt", "Rekt News", "https://rekt.news/rss.xml", "HTTP 500", domain="rekt.news"),
    _dead("coinbase_blog", "Coinbase Blog", "https://www.coinbase.com/blog/rss", "HTTP 403 (bot-blocked)", domain="coinbase.com"),
    _dead("tokeninsight", "TokenInsight", "https://tokeninsight.com/en/rss", "HTTP 403 (bot-blocked)"),
    _dead("forbes_crypto", "Forbes Digital Assets", "https://www.forbes.com/digital-assets/feed/", "HTTP 404 (reached via Google News site: search instead)"),
    _dead("arabianbusiness_rss", "Arabian Business", "https://www.arabianbusiness.com/rss", "Refuses Seethru's User-Agent (HTTP 403); covered by gulf_outlets_gn", region="uae"),
    _dead("agbi_rss", "AGBI", "https://www.agbi.com/feed/", "Refuses Seethru's User-Agent (HTTP 405); covered by gulf_outlets_gn", region="uae"),
    _dead("zawya_rss", "Zawya", "https://www.zawya.com/en/rss", "HTTP 404 / HTML only; covered by gulf_outlets_gn", region="uae"),
    _dead("wam_rss", "WAM", "https://www.wam.ae/en/rss", "Returns HTML, not RSS; covered by gulf_outlets_gn", region="uae"),
    _dead("alarabiya", "Al Arabiya English", "https://english.alarabiya.net/feed/rss1", "Connection reset", region="mena"),
    _dead("reddit_cryptocurrency", "Reddit r/CryptoCurrency", "https://www.reddit.com/r/CryptoCurrency/.rss",
          "HTTP 429/404 for non-browser User-Agents (needs OAuth app); not bypassed", region="community", parser="rss"),
    _dead("reddit_ethereum", "Reddit r/ethereum", "https://www.reddit.com/r/ethereum/.rss", "HTTP 429 (same Reddit block)", region="community"),
    _dead("reddit_solana", "Reddit r/solana", "https://www.reddit.com/r/solana/.rss", "HTTP 429 (same Reddit block)", region="community"),
    _dead("cryptocurrency_cv", "cryptocurrency.cv API", "https://cryptocurrency.cv/api/archive", "HTTP 404 (service gone)", kind="api"),
    _dead("cryptocompare_news", "CryptoCompare News API", "https://min-api.cryptocompare.com/data/v2/news/", "HTTP 401 (free tier retired)", kind="api"),
    _dead("cryptopanic", "CryptoPanic", "https://cryptopanic.com/news/rss/", "HTTP 410 (free plan discontinued)", kind="api"),
    _dead("coingecko_news", "CoinGecko news API", "https://api.coingecko.com/api/v3/news", "HTTP 401 (paid plan only)", kind="api"),
    _dead("bluesky_search", "Bluesky search", "https://public.api.bsky.app/xrpc/app.bsky.feed.searchPosts", "HTTP 403 (auth required)", region="community", kind="search"),
    _dead("coincap", "CoinCap API", "https://api.coincap.io/v2/assets", "DNS failure from this network", kind="api"),
    _dead("yahoo_news_search", "Yahoo News search RSS", "https://news.search.yahoo.com/rss", "HTTP 500", kind="search"),
    _dead("fatf", "FATF", "https://www.fatf-gafi.org/en/rss.xml", "HTTP 403 (bot-blocked)"),
    _dead("imf", "IMF", "https://www.imf.org/en/News/rss", "HTTP 404"),
    _dead("esma", "ESMA", "https://www.esma.europa.eu/rss.xml", "Entries carry no dates (unusable for recency)"),
    _dead("ofac", "US Treasury OFAC", "https://ofac.treasury.gov/recent-actions/rss.xml", "Read timeout from this network"),
    # deliberately excluded (work, but low editorial value / SEO content farms)
    _dead("livebitcoinnews", "LiveBitcoinNews", "https://www.livebitcoinnews.com/feed/", "Excluded by choice: SEO content farm"),
    _dead("bitcoinsistemi", "Bitcoinsistemi", "https://en.bitcoinsistemi.com/feed/", "Excluded by choice: SEO content farm"),
    _dead("coinotag", "CoinoTag", "https://en.coinotag.com/feed", "Excluded by choice: content farm, ~5 s responses"),
    _dead("thecoinrepublic", "The Coin Republic", "https://www.thecoinrepublic.com/feed/", "Excluded by choice: SEO content farm"),
    _dead("tradingview_ideas", "TradingView Ideas", "https://www.tradingview.com/feed/", "Excluded by choice: user chart ideas, not news"),
]

# How long one copy of a source stays fresh, as a multiple of news_aggregator.CACHE_TTL (5 min). Asking an outlet more often than
# it publishes only costs both sides: official bodies post a few items a day, news outlets a few an hour.
_SLOW_MOVING = {"sec_press", "sec_litigation", "cftc", "fed_press", "ecb_press", "boe", "fca", "fsb", "doj", "sfc_hk", "whitehouse",
                "chainalysis", "ethereum_blog", "wamda", "forbes_me", "fintechnews_me", "nftevening", "llama_hacks"}


def refresh_factor(s: Source) -> float:
    if s.id in _SLOW_MOVING:
        return 6.0
    if s.parser == "gnews":
        return 4.0      # also for a visitor's own search: the copy is shared by everybody who asks the same
    if s.role == "market" or s.query:
        return 1.0
    return 2.0


BY_ID: dict[str, Source] = {s.id: s for s in SOURCES}
assert len(BY_ID) == len(SOURCES), "duplicate source id"

# Domains of outlets that have no registry entry of their own but whose region is known
# (reached through Google News / Bing / GDELT).
DOMAIN_REGIONS: dict[str, tuple[str, str]] = {
    "khaleejtimes.com": ("Khaleej Times", "uae"), "zawya.com": ("Zawya", "uae"), "arabianbusiness.com": ("Arabian Business", "uae"),
    "wam.ae": ("WAM", "uae"), "agbi.com": ("AGBI", "uae"), "gulfbusiness.com": ("Gulf Business", "uae"),
    "gulftoday.ae": ("Gulf Today", "uae"), "emirates247.com": ("Emirates 24|7", "uae"), "mediaoffice.ae": ("Dubai Media Office", "uae"),
    "thenationalnews.com": ("The National", "uae"), "gulfnews.com": ("Gulf News", "uae"), "tradearabia.com": ("TradeArabia", "uae"),
    "emaratalyoum.com": ("Emarat Al Youm", "uae"), "alkhaleej.ae": ("Al Khaleej", "uae"), "dubaiofw.ae": ("Dubai Future", "uae"),
    "alarabiya.net": ("Al Arabiya", "mena"), "arabnews.com": ("Arab News", "mena"), "aljazeera.com": ("Al Jazeera", "mena"),
    "saudigazette.com.sa": ("Saudi Gazette", "mena"), "zawya.com/en": ("Zawya", "uae"), "thepeninsulaqatar.com": ("The Peninsula", "mena"),
    "menafn.com": ("MENAFN", "mena"), "wamda.com": ("Wamda", "mena"), "magnitt.com": ("MAGNiTT", "mena"),
}

# Syndicators / aggregators: shown, but never counted as an independent outlet.
SYNDICATORS = {
    "msn.com", "yahoo.com", "finance.yahoo.com", "news.yahoo.com", "uk.finance.yahoo.com", "flipboard.com", "newsbreak.com",
    "dailyhunt.in", "smartnews.com", "apple.news", "ground.news", "newsnow.co.uk", "news.google.com", "bing.com", "biztoc.com",
    "ca.finance.yahoo.com", "au.finance.yahoo.com", "in.finance.yahoo.com", "sg.finance.yahoo.com",
    # price pages / exchanges / social / press-release wires: shown, never counted as independent reporting
    "coinmarketcap.com", "coingecko.com", "binance.com", "coinbase.com", "kraken.com", "bybit.com", "okx.com", "crypto.com",
    "moomoo.com", "tradingview.com", "substack.com", "medium.com", "reddit.com", "x.com", "twitter.com", "youtube.com",
    "facebook.com", "linkedin.com", "openpr.com", "prnewswire.com", "globenewswire.com", "businesswire.com", "accesswire.com",
    "einpresswire.com", "newsfilecorp.com", "menafn.com", "biggo.com", "finance.biggo.com", "pluang.com",
    # brokers / exchanges writing about the markets they sell, and link aggregators (seen live as "independent outlets")
    "primexbt.com", "weex.com", "lcx.com", "bleap.finance", "bleap.com", "robinhood.com", "ig.com", "phemex.com", "bitfinex.com",
    "etoro.com", "fxcm.com", "cryptonews.net", "howl.link", "stocktwits.com",
}
# The same companies when only a display name is known (Google News sometimes omits the domain).
SYNDICATOR_NAMES = {"primexbt", "weex", "lcx exchange", "bleap", "robinhood", "ig", "phemex", "cryptonews.net", "howl.link", "stocktwits"}

# SEO / price-prediction / exchange-marketing pages that Google News surfaces as if they were outlets (live: "Traders Union"
# was the second "independent outlet" corroborating BONK; BigGo Finance re-posts others' stories). They stay visible in a
# story's `articles` but are never counted in source_count or in corroboration.
CONTENT_FARMS = {
    "tradersunion.com", "biggo.com", "finance.biggo.com", "coincodex.com", "changelly.com", "coinlore.com", "bitget.com",
    "mexc.com", "gate.io", "kucoin.com", "bingx.com", "bitrue.com", "cryptorank.io", "pluang.com", "moomoo.com",
}


def is_content_farm(domain: str) -> bool:
    d = (domain or "").lower()
    d = d[4:] if d.startswith("www.") else d
    return d in CONTENT_FARMS or any(d.endswith("." + f) for f in CONTENT_FARMS)


_DOMAIN_INDEX: dict[str, Source] = {}
for _s in SOURCES:
    if _s.enabled and _s.domain and _s.role == "articles" and _s.kind == "rss":
        _DOMAIN_INDEX.setdefault(_s.domain, _s)


# Several feeds of one outlet share a single outlet identity.
OUTLET_GROUP: dict[str, tuple[str, str]] = {
    "cnbc_top": ("cnbc", "CNBC"), "cnbc_finance": ("cnbc", "CNBC"),
    "sec_press": ("sec", "SEC"), "sec_litigation": ("sec", "SEC"),
    "defiant": ("defiant", "The Defiant"),
    "khaleejtimes": ("khaleejtimes", "Khaleej Times"), "khaleejtimes_uae": ("khaleejtimes", "Khaleej Times"),
}


def is_publisher(s: "Source") -> bool:
    """An outlet or authority with its own feed. A search on Google News or a price API is a feed, not somebody who reports."""
    return s.kind == "rss" and s.role == "articles"


def source_outlet(s: "Source") -> tuple[str, str]:
    """(outlet_id, outlet_name) for a direct feed."""
    if s.id in OUTLET_GROUP:
        return OUTLET_GROUP[s.id]
    return s.id, s.name


def domain_outlet(domain: str) -> tuple[str, str, str, int] | None:
    """Known outlet for a domain -> (source_id, name, region, priority)."""
    d = (domain or "").lower()
    if d.startswith("www."):
        d = d[4:]
    s = _DOMAIN_INDEX.get(d)
    if s is None:
        # subdomain of a known outlet (e.g. markets.coindesk.com)
        for known, src in _DOMAIN_INDEX.items():
            if d.endswith("." + known):
                s = src
                break
    if s is not None:
        sid, name = source_outlet(s)
        return sid, name, s.region, s.priority
    gn = [x for x in SOURCES if x.domain == d and x.id.endswith("_gn")]
    if gn:
        base = gn[0].name.split(" (via")[0]
        return gn[0].id[:-3], base, gn[0].region, gn[0].priority
    if d in DOMAIN_REGIONS:
        name, region = DOMAIN_REGIONS[d]
        return d.split(".")[0], name, region, 2
    return None


def enabled_sources() -> list[Source]:
    return [s for s in SOURCES if s.enabled]
