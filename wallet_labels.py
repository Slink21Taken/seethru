"""
wallet_labels.py -- who a large wallet belongs to, when somebody has published it.

"One wallet holds 63% of the supply" means one thing when the wallet is Binance's and another when nobody knows whose it is.
Seethru used to assume that the big wallets of a widely held token were exchanges and dropped the points for all of them;
OFFICIAL TRUMP, 63% in a single unidentified wallet, scored 0/100 that way. Now only a wallet with a published label is
treated as an exchange, and only a wallet with a label may be called one (synthesize.py, validators.py).

wallet_labels.json says where each label comes from. A missing label means "not identified", never "not an exchange".
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

_FILE = Path(__file__).with_name("wallet_labels.json")


@lru_cache(maxsize=1)
def _labels() -> dict[str, tuple[str, str]]:
    tree = json.loads(_FILE.read_text(encoding="utf-8"))["wallets"]
    return {address: (name, source) for source, names in tree.items() for name, addresses in names.items() for address in addresses}


def label_for(address: str | None) -> dict[str, str] | None:
    """{"name": "Binance", "kind": "exchange", "source": ...} for a published exchange wallet, else None."""
    if not isinstance(address, str) or not address:
        return None
    hit = _labels().get(address.lower() if address.startswith("0x") else address)
    return {"name": hit[0], "kind": "exchange", "source": hit[1]} if hit else None
