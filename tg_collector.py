"""
Telegram collector (background ingestion, Part 1 of the pipeline).

Connects as a regular user account (via Telethon/MTProto) to a list of
PUBLIC channels you've already joined manually, and listens for new
messages in real time -- no polling, genuine push.

First run will prompt interactively in the terminal for:
  - your phone number (with country code)
  - the login code Telegram sends to your Telegram app
  - your 2FA password, if enabled

After that, a .session file is saved and you won't be re-prompted.

Required in .env (or exported in your shell):
  TELEGRAM_API_ID=your_api_id
  TELEGRAM_API_HASH=your_api_hash

Fill in CHANNEL_USERNAMES below with the public channels to monitor,
e.g. "cryptoalpha_calls" (no @, no https://t.me/ prefix needed).
"""

from __future__ import annotations

import os
import re
import sys

from dotenv import load_dotenv
from telethon import TelegramClient, events

load_dotenv()

API_ID = os.environ.get("TELEGRAM_API_ID")
API_HASH = os.environ.get("TELEGRAM_API_HASH")
SESSION_NAME = os.environ.get("TELEGRAM_SESSION_NAME", "sentinel_collector")

# ---------------------------------------------------------------------------
# PLACEHOLDER — put the public channels you've joined here (no @ prefix)
# ---------------------------------------------------------------------------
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
    "CryptoRankNews"
]
# ---------------------------------------------------------------------------

# Cheap deterministic prefilter -- runs before ANYTHING touches an LLM.
# Goal: cut obvious noise (reactions, pure emoji, short chatter) so we're
# not spending Groq calls on messages with no extractable signal.
#
# Tuned against real caller-channel + news-channel samples. Two findings
# that drove the update:
#   1. Caller channels run a two-phase pattern: hype/anticipation messages
#      ("drops in 30 mins", "turn notis on") with NO CA/ticker, followed
#      later by the actual drop message with the CA. The hype phase has
#      real signal (it's the pre-launch warning) but used none of the old
#      launch keywords -- it needed its own category.
#   2. Formal news channels (market-report style) rarely use "breaking/
#      announce/partnership" -- they just state price/market facts in
#      plain prose. Added market-report-shaped patterns (price levels,
#      % moves, market cap figures) as their own signal.
CA_PATTERN = re.compile(r"\b[A-Za-z0-9]{32,44}\b")  # loose Solana/EVM-ish address shape
TICKER_PATTERN = re.compile(r"\$[A-Za-z]{2,10}\b")

LAUNCH_KEYWORDS = re.compile(
    r"\b(launch|launched|launching|deploy|deployed|CA:|contract|liquidity|mint|presale|fair\s?launch|insider\s?launch)\b",
    re.IGNORECASE,
)

# Pre-drop hype/anticipation phase -- precedes the actual CA post, no
# address or ticker present yet, but it's a real precursor signal.
HYPE_SEQUENCE_KEYWORDS = re.compile(
    r"\b(drops?\s?in|dropping\s?in|call\s?drops?|get\s?ready|turn\s?(on\s?)?notis|"
    r"notifications?\s?on|stay\s?(sharp|alert|active)|ape\s?it|ape\s?in|"
    r"top\s?tier\s?insider|insider\s?info|load\s?(up|ur|your)|prepare\s?(your)?\s?bags|"
    r"minutes?\s?(left|till)|hours?\s?(left|till|from\s?now))\b",
    re.IGNORECASE,
)

NEWS_KEYWORDS = re.compile(
    r"\b(breaking|announce|announced|partnership|listing|SEC|regulation|ETF|acquisition|"
    r"funding\s?round|seed\s?round|shutting\s?down|shuts?\s?down|unlock)\b",
    re.IGNORECASE,
)

# Market-report-shaped prose: price levels, % moves, market cap, dominance --
# the stuff formal news/analytics channels post without ever saying "breaking".
MARKET_REPORT_PATTERN = re.compile(
    r"(\$[0-9][\d,]*\.?\d*[BMK]?\b|\b\d{1,3}(\.\d+)?%\s?(gain|drop|up|down|pullback)?|"
    r"market\s?cap|dominance|fear\s?(and|&)\s?greed|all-?time\s?high|\bATH\b)",
    re.IGNORECASE,
)


def passes_prefilter(text: str) -> bool:
    """
    Returns True if this message is even worth sending to extraction.
    Deliberately permissive -- false positives here just cost an LLM call,
    false negatives here mean we silently lose a real signal. Bias toward
    letting things through when unsure.
    """
    if not text or len(text.strip()) < 8:
        return False
    if CA_PATTERN.search(text):
        return True
    if TICKER_PATTERN.search(text):
        return True
    if LAUNCH_KEYWORDS.search(text):
        return True
    if HYPE_SEQUENCE_KEYWORDS.search(text):
        return True
    if NEWS_KEYWORDS.search(text):
        return True
    if MARKET_REPORT_PATTERN.search(text):
        return True
    return False


def _check_config():
    if not API_ID or not API_HASH:
        print(
            "Missing TELEGRAM_API_ID / TELEGRAM_API_HASH.\n"
            "Set them in a .env file next to this script, or export them in your shell."
        )
        sys.exit(1)
    if any("some_" in c for c in CHANNEL_USERNAMES):
        print(
            "⚠️  CHANNEL_USERNAMES still has placeholder values.\n"
            "   Edit telegram_collector.py and list the real public channels you've joined.\n"
        )


async def main():
    _check_config()

    client = TelegramClient(SESSION_NAME, int(API_ID), API_HASH)

    @client.on(events.NewMessage(chats=CHANNEL_USERNAMES))
    async def handler(event):
        text = event.raw_text or ""
        chat = await event.get_chat()
        source_name = getattr(chat, "username", None) or getattr(chat, "title", "unknown")

        if not passes_prefilter(text):
            print(f"[filtered]  ({source_name}) \"{text[:50]}...\"")
            return

        print(f"[collected] ({source_name}) \"{text[:80]}\"")

        # --- Hook point ---
        # This is where a message that passed the prefilter should be
        # handed off to the extraction queue (worker_cli.py's ExtractionWorker,
        # or whatever replaces the CLI once this is wired end-to-end).
        # For now this just prints -- wiring to the real queue is the next step.
        #
        # Example shape once wired:
        #   raw_msg = RawMessage(source=f"telegram:{source_name}",
        #                         timestamp=str(event.date), text=text)
        #   await worker.enqueue(raw_msg)

    print(f"Listening on: {', '.join(CHANNEL_USERNAMES)}")
    print("Press Ctrl+C to stop.\n")

    await client.start()
    await client.run_until_disconnected()


if __name__ == "__main__":
    import asyncio

    asyncio.run(main())
