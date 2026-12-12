"""
sentinel_agent/schemas.py -- request models for the agent / claim endpoints (pydantic).

Memory design (stateless server): the CLIENT sends the last few turns and the
entities the server returned earlier (``done.agent.entities``). Nothing here is
trusted: history is length-capped and cleaned, entities are re-validated, and
the loop puts both into ONE delimited context block -- never as assistant-role
messages -- so a hostile history cannot impersonate the model.
"""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from safety import MAX_QUERY_CHARS, clean_text

MAX_HISTORY_TURNS = 6
MAX_HISTORY_CHARS = 600
MAX_ENTITIES = 5

_EVM = re.compile(r"^0x[a-fA-F0-9]{40}$")
_SOLANA = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
_TICKER = re.compile(r"^[A-Za-z0-9]{1,15}$")
_CHAINS = {"solana", "ethereum", "base", "bsc", "arbitrum", "polygon", "optimism", "avalanche"}


class HistoryTurn(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(..., max_length=2000)

    @field_validator("text")
    @classmethod
    def _clean(cls, v: str) -> str:
        return clean_text(v, max_len=MAX_HISTORY_CHARS)


class EntityRef(BaseModel):
    """A token the conversation is about. At least a valid address or a ticker is required."""
    kind: Literal["token"] = "token"
    ticker: str | None = Field(default=None, max_length=20)
    address: str | None = Field(default=None, max_length=64)
    chain: str | None = Field(default=None, max_length=20)
    name: str | None = Field(default=None, max_length=60)

    @field_validator("ticker")
    @classmethod
    def _ticker(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip().lstrip("$")
        if not _TICKER.fullmatch(v):
            raise ValueError("invalid ticker")
        return v.upper()

    @field_validator("address")
    @classmethod
    def _address(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if not (_EVM.fullmatch(v) or _SOLANA.fullmatch(v)):
            raise ValueError("invalid address")
        return v

    @field_validator("chain")
    @classmethod
    def _chain(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip().lower()
        if v not in _CHAINS:
            raise ValueError("unsupported chain")
        return v

    @field_validator("name")
    @classmethod
    def _name(cls, v: str | None) -> str | None:
        return clean_text(v, max_len=60) or None if v else None

    def model_post_init(self, __context) -> None:  # noqa: D401
        if not self.ticker and not self.address:
            raise ValueError("entity needs a ticker or an address")


class AgentRequest(BaseModel):
    """Body of POST /agent/stream (and /claims/check)."""
    query: str = Field(..., min_length=1, max_length=MAX_QUERY_CHARS)
    history: list[HistoryTurn] = Field(default_factory=list, max_length=MAX_HISTORY_TURNS)
    entities: list[EntityRef] = Field(default_factory=list, max_length=MAX_ENTITIES)

    @field_validator("query")
    @classmethod
    def _clean(cls, v: str) -> str:
        cleaned = clean_text(v)
        if not cleaned:
            raise ValueError("query must contain text")
        return cleaned
