"""Settings loaded from the .env file at the repository root."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(__file__).resolve().parent / "data"

load_dotenv(ROOT / ".env")


def _float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    return float(raw) if raw else default


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "y", "on")


def _int_list(name: str) -> list[int]:
    raw = os.getenv(name, "")
    return [int(x) for x in raw.replace(" ", "").split(",") if x]


@dataclass(frozen=True)
class Settings:
    api_key: str = field(default_factory=lambda: os.getenv("ODDSPAPI_API_KEY", "").strip())
    sharp_bookmaker: str = field(default_factory=lambda: os.getenv("SHARP_BOOKMAKER", "pinnacle+30").strip())
    soft_bookmaker: str = field(default_factory=lambda: os.getenv("SOFT_BOOKMAKER", "betika").strip())
    tournament_ids: list[int] = field(default_factory=lambda: _int_list("TOURNAMENT_IDS"))
    min_ev_percent: float = field(default_factory=lambda: _float("MIN_EV_PERCENT", 3.0))
    min_exec_ev_percent: float = field(default_factory=lambda: _float("MIN_EXEC_EV_PERCENT", 1.0))
    stake_amount: float = field(default_factory=lambda: _float("STAKE_AMOUNT", 50.0))
    executor_url: str = field(default_factory=lambda: os.getenv("EXECUTOR_URL", "http://127.0.0.1:8787").strip())
    # Kenya: withholding tax on net winnings, excise duty on the stake.
    wht_enabled: bool = field(default_factory=lambda: _bool("WHT_ENABLED", True))
    wht_rate: float = field(default_factory=lambda: _float("WHT_RATE", 0.20))
    excise_rate: float = field(default_factory=lambda: _float("EXCISE_RATE", 0.0))

    @property
    def tax(self):
        from .evmath import TaxModel

        return TaxModel(wht_rate=self.wht_rate if self.wht_enabled else 0.0, excise_rate=self.excise_rate)

    def require_key(self) -> str:
        if not self.api_key:
            raise SystemExit(
                "ODDSPAPI_API_KEY is not set. Copy .env.example to .env and put your key there."
            )
        return self.api_key
