from __future__ import annotations

from dotenv import load_dotenv
load_dotenv()

import asyncio
import random
import time
from dataclasses import dataclass

from groq import Groq
from groq import RateLimitError, APIStatusError

from extract import RawMessage, Extraction, extract_batch

# ---------------------------------------------------------------------------
# Groq keys come from the environment (.env): GROQ_API_KEYS="k1,k2,k3" for a
# rotation pool, or the single GROQ_API_KEY. They were previously hard-coded
# here in plain text -- never put key material in source files.
# ---------------------------------------------------------------------------
import os

GROQ_API_KEYS = [k.strip() for k in os.environ.get("GROQ_API_KEYS", os.environ.get("GROQ_API_KEY", "")).split(",")
                 if k.strip()]
# ---------------------------------------------------------------------------

BATCH_WINDOW_SECONDS = 10      # how long to buffer before draining a batch
MAX_BATCH_SIZE = 15            # don't send oversized batches in one call
MAX_RETRIES_PER_BATCH = 4      # across key rotation + backoff
BASE_BACKOFF_SECONDS = 2.0     # exponential backoff base


@dataclass
class KeyPool:
    keys: list[str]
    _index: int = 0

    def __post_init__(self):
        self.clients = [Groq(api_key=k) for k in self.keys]

    def next_client(self) -> tuple[int, Groq]:
        """Round-robin to the next key, returns (key_index, client)."""
        client = self.clients[self._index]
        idx = self._index
        self._index = (self._index + 1) % len(self.clients)
        return idx, client


def _looks_like_placeholder(keys: list[str]) -> bool:
    return any(k.startswith("gsk_PLACEHOLDER") for k in keys)


class ExtractionWorker:
    def __init__(self, key_pool: KeyPool):
        self.key_pool = key_pool
        self.queue: asyncio.Queue[RawMessage] = asyncio.Queue()
        self._stop = False

    async def enqueue(self, msg: RawMessage):
        await self.queue.put(msg)

    async def run(self):
        """Background loop: drain the queue in timed batches."""
        while not self._stop:
            batch = await self._collect_batch()
            if batch:
                await self._process_batch(batch)
            else:
                await asyncio.sleep(0.5)

    async def flush_now(self):
        """Force-drain whatever is currently queued, no wait."""
        batch = []
        while not self.queue.empty() and len(batch) < MAX_BATCH_SIZE:
            batch.append(self.queue.get_nowait())
        if batch:
            await self._process_batch(batch)
        else:
            print("[worker] nothing queued to flush")

    async def _collect_batch(self) -> list[RawMessage]:
        """Wait up to BATCH_WINDOW_SECONDS collecting messages, or until MAX_BATCH_SIZE."""
        batch: list[RawMessage] = []
        deadline = time.monotonic() + BATCH_WINDOW_SECONDS

        try:
            first = await asyncio.wait_for(self.queue.get(), timeout=BATCH_WINDOW_SECONDS)
            batch.append(first)
        except asyncio.TimeoutError:
            return batch  # nothing arrived this window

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
        print(f"\n[worker] processing batch of {len(batch)} message(s)...")

        attempt = 0
        last_error: Exception | None = None

        while attempt < MAX_RETRIES_PER_BATCH:
            key_idx, client = self.key_pool.next_client()
            try:
                results: list[Extraction] = await asyncio.to_thread(
                    extract_batch, batch, client
                )
                self._print_results(batch, results)
                return
            except RateLimitError as e:
                last_error = e
                backoff = BASE_BACKOFF_SECONDS * (2 ** attempt) + random.uniform(0, 1)
                print(
                    f"[worker] key[{key_idx}] rate-limited "
                    f"(attempt {attempt + 1}/{MAX_RETRIES_PER_BATCH}), "
                    f"backing off {backoff:.1f}s and rotating key..."
                )
                await asyncio.sleep(backoff)
                attempt += 1
            except APIStatusError as e:
                last_error = e
                print(f"[worker] key[{key_idx}] API error: {e}. Rotating key and retrying...")
                attempt += 1
                await asyncio.sleep(1.0)
            except Exception as e:
                last_error = e
                print(f"[worker] unexpected error: {e}")
                attempt += 1
                await asyncio.sleep(1.0)

        print(
            f"[worker] batch FAILED after {MAX_RETRIES_PER_BATCH} attempts "
            f"across rotated keys. Last error: {last_error}"
        )
        print("[worker] dropping batch for now — in the real pipeline this would requeue to the warm store as 'pending'.")

    def _print_results(self, batch: list[RawMessage], results: list[Extraction]):
        for msg, ext in zip(batch, results):
            status = "FAILED-PARSE" if ext.extraction_failed else ("relevant" if ext.is_relevant else "noise")
            print(f"  [{status}] ({msg.source}) \"{msg.text[:50]}...\"")
            if not ext.extraction_failed and ext.is_relevant:
                print(
                    f"      type={ext.claim_type} ticker={ext.ticker} "
                    f"ca={ext.contract_address} chain={ext.chain} "
                    f"conf={ext.confidence:.2f}"
                )
                print(f"      summary: {ext.summary}")


async def cli_input_loop(worker: ExtractionWorker):
    print("Type a message to enqueue it. Commands: 'flush' = drain now, 'quit' = exit.\n")
    loop = asyncio.get_event_loop()
    while True:
        line = await loop.run_in_executor(None, input, "> ")
        line = line.strip()
        if not line:
            continue
        if line.lower() == "quit":
            worker._stop = True
            break
        if line.lower() == "flush":
            await worker.flush_now()
            continue
        msg = RawMessage(source="cli:manual", timestamp=str(time.time()), text=line)
        await worker.enqueue(msg)
        print(f"[cli] queued ({worker.queue.qsize()} pending, auto-drains every {BATCH_WINDOW_SECONDS}s)")


async def main():
    if _looks_like_placeholder(GROQ_API_KEYS):
        print(
            "⚠️  You're still using placeholder Groq keys in GROQ_API_KEYS.\n"
            "   Edit worker_cli.py and swap in your real keys before this will work.\n"
        )

    key_pool = KeyPool(GROQ_API_KEYS)
    worker = ExtractionWorker(key_pool)

    worker_task = asyncio.create_task(worker.run())
    await cli_input_loop(worker)
    worker_task.cancel()


if __name__ == "__main__":
    asyncio.run(main())
