"""exchanges.py: the exchanges' own spot market lists, read offline from canned bodies."""
from __future__ import annotations

import pytest

import exchanges


class _Resp:
    def __init__(self, status: int, body):
        self.status_code = status
        self._body = body

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


BODIES = {
    "binance": {"symbols": [
        {"symbol": "PEPEUSDT", "status": "TRADING", "baseAsset": "PEPE", "quoteAsset": "USDT"},
        {"symbol": "PEPEEUR", "status": "TRADING", "baseAsset": "PEPE", "quoteAsset": "EUR"},
        {"symbol": "1000SATSUSDT", "status": "TRADING", "baseAsset": "1000SATS", "quoteAsset": "USDT"},
        {"symbol": "OLDUSDT", "status": "BREAK", "baseAsset": "OLD", "quoteAsset": "USDT"},
    ]},
    "okx": {"data": [{"instId": "PEPE-USDT", "baseCcy": "PEPE", "quoteCcy": "USDT", "state": "live"},
                     {"instId": "NEW-USDT", "baseCcy": "NEW", "quoteCcy": "USDT", "state": "preopen"}]},
    "bybit": {"result": {"list": [{"symbol": "WIFUSDT", "baseCoin": "WIF", "quoteCoin": "USDT", "status": "Trading"}]}},
    "coinbase": [{"id": "PEPE-USD", "base_currency": "PEPE", "quote_currency": "USD", "status": "online", "trading_disabled": False},
                 {"id": "HALT-USD", "base_currency": "HALT", "quote_currency": "USD", "status": "online", "trading_disabled": True}],
    "kraken": {"result": {"XXBTZUSD": {"wsname": "XBT/USD", "status": "online"}, "XDGUSD": {"wsname": "XDG/USD", "status": "online"},
                          "BONKUSD": {"wsname": "BONK/USD", "status": "online"}, "OFFUSD": {"wsname": "OFF/USD", "status": "cancel_only"}}},
}


@pytest.fixture
def http(monkeypatch):
    """Serve BODIES by exchange; record every URL fetched; per-exchange overrides via ``http.override[id] = (status, body)``."""
    class H:
        calls: list[str] = []
        override: dict[str, tuple[int, object]] = {}

    def fake_get(url, headers=None, timeout=None):
        H.calls.append(url)
        if "currencies/" in url:
            base = url.rsplit("/", 1)[1]
            if base == "PEPE":
                return _Resp(200, {"id": "PEPE", "supported_networks": [
                    {"id": "ethereum", "status": "online", "contract_address": "0x6982508145454ce325ddbe47a25d4ec3d2311933"}]})
            if base == "BTC":
                return _Resp(200, {"id": "BTC", "supported_networks": [{"id": "bitcoin", "status": "online", "contract_address": ""}]})
            return _Resp(404, {"message": "NotFound"})
        for ex_id, ex in exchanges.EXCHANGES.items():
            if url == ex.api_url:
                status, body = H.override.get(ex_id, (200, BODIES[ex_id]))
                if isinstance(body, BaseException) and not isinstance(body, ValueError):
                    raise body
                return _Resp(status, body)
        raise AssertionError(f"unexpected URL {url}")

    monkeypatch.setattr(exchanges.requests, "get", fake_get)
    H.calls = []
    H.override = {}
    exchanges.clear()
    yield H
    exchanges.clear()


def test_listed_ticker_names_quotes_and_a_pair_link(http):
    res = exchanges.listing("binance", "$pepe")
    assert res["status"] == "listed" and res["ticker"] == "PEPE" and res["quotes"] == ["USDT", "EUR"]
    assert res["url"] == "https://www.binance.com/en/trade/PEPE_USDT" and res["read_at"]


def test_not_listed_and_non_trading_pairs_do_not_count(http):
    assert exchanges.listing("binance", "WIF")["status"] == "not_listed"
    assert exchanges.listing("binance", "OLD")["status"] == "not_listed"         # status BREAK
    assert exchanges.listing("okx", "NEW")["status"] == "not_listed"             # preopen, not live
    assert exchanges.listing("coinbase", "HALT")["status"] == "not_listed"       # trading disabled
    assert exchanges.listing("kraken", "OFF")["status"] == "not_listed"          # cancel_only


def test_each_exchange_parser(http):
    assert exchanges.listing("okx", "PEPE")["status"] == "listed"
    assert exchanges.listing("bybit", "WIF")["url"] == "https://www.bybit.com/en/trade/spot/WIF/USDT"
    assert exchanges.listing("coinbase", "PEPE")["quotes"] == ["USD"]
    assert exchanges.listing("kraken", "BONK")["status"] == "listed"


def test_kraken_codes_are_translated(http):
    assert exchanges.listing("kraken", "BTC")["status"] == "listed"      # Kraken writes XBT
    assert exchanges.listing("kraken", "DOGE")["status"] == "listed"     # and XDG


def test_unit_prefixed_codes_match_the_plain_ticker(http):
    res = exchanges.listing("binance", "SATS")
    assert res["status"] == "listed" and res["base"] == "1000SATS"


@pytest.mark.parametrize("override", [(429, {}), (451, {}), (200, ValueError("not json")), (200, {"symbols": []}),
                                      (200, ConnectionError("down"))])
def test_a_failed_read_is_unavailable_never_not_listed(http, override):
    http.override["binance"] = override
    res = exchanges.listing("binance", "PEPE")
    assert res["status"] == "unavailable" and res["detail"]


def test_lists_are_cached_and_failures_cached_briefly(http):
    exchanges.listing("binance", "PEPE")
    exchanges.listing("binance", "WIF")
    assert sum(1 for u in http.calls if "binance" in u) == 1
    http.override["okx"] = (500, {})
    exchanges.listing("okx", "PEPE")
    exchanges.listing("okx", "PEPE")
    assert sum(1 for u in http.calls if "okx" in u) == 1          # the failure is remembered for a minute, not retried per claim


def test_unknown_exchange_and_empty_ticker(http):
    assert exchanges.listing("ftx", "PEPE")["status"] == "unavailable"
    assert exchanges.listing("binance", "  ")["status"] == "unavailable"


def test_coinbase_contracts(http):
    assert exchanges.coinbase_contracts("PEPE") == [
        {"network": "ethereum", "contract_address": "0x6982508145454ce325ddbe47a25d4ec3d2311933", "status": "online"}]
    assert exchanges.coinbase_contracts("BTC") == []          # a native coin has no contract
    assert exchanges.coinbase_contracts("NOPE") is None       # could not be read


def test_same_address_rules():
    assert exchanges.same_address("0xABCdef0000000000000000000000000000000001", "0xabcdef0000000000000000000000000000000001")
    assert not exchanges.same_address("So1anaAddrAbc", "so1anaaddrabc")        # base58 is case-sensitive
    assert not exchanges.same_address(None, "0x1")
