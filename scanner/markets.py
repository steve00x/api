"""Asian Handicap market catalogue helpers.

OddsPapi models soccer Asian Handicap as marketType "spreads" with outcomes
"1" (home, participant1) and "2" (away). Every line has its own marketId, and
`handicap` is stated from the home side: -0.25 means home -0.25 / away +0.25.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

SOCCER = 10
AH_MARKET_TYPE = "spreads"
PERIODS = {"fulltime": "Full Time", "p1": "1st Half"}


@dataclass(frozen=True)
class AHMarket:
    marketId: int
    period: str           # "fulltime" or "p1"
    handicap: float       # home side line
    homeOutcomeId: int
    awayOutcomeId: int
    marketName: str

    @property
    def period_label(self) -> str:
        return PERIODS.get(self.period, self.period)

    def side_line(self, side: str) -> float:
        return self.handicap if side == "home" else -self.handicap


def is_asian_handicap(m: dict) -> bool:
    return (
        m.get("sportId") == SOCCER
        and m.get("marketType") == AH_MARKET_TYPE
        and m.get("period") in PERIODS
        and not m.get("playerProp")
        and len(m.get("outcomes") or []) == 2
    )


def parse_ah_markets(catalogue: list[dict]) -> list[AHMarket]:
    out = []
    for m in catalogue:
        if not is_asian_handicap(m):
            continue
        by_name = {str(o.get("outcomeName")).strip(): o["outcomeId"] for o in m["outcomes"]}
        if "1" in by_name and "2" in by_name:
            home, away = by_name["1"], by_name["2"]
        else:  # unexpected names: keep catalogue order (home first)
            home, away = m["outcomes"][0]["outcomeId"], m["outcomes"][1]["outcomeId"]
        out.append(
            AHMarket(
                marketId=int(m["marketId"]),
                period=m["period"],
                handicap=float(m.get("handicap") or 0.0),
                homeOutcomeId=int(home),
                awayOutcomeId=int(away),
                marketName=m.get("marketName", ""),
            )
        )
    out.sort(key=lambda a: (a.period, a.handicap))
    return out


def save_ah_markets(markets: list[AHMarket], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([asdict(m) for m in markets], indent=2))


def load_ah_markets(path: Path) -> dict[int, AHMarket]:
    return {m["marketId"]: AHMarket(**m) for m in json.loads(path.read_text())}


def format_line(line: float) -> str:
    """-0.25 -> '-0.25', 0.5 -> '+0.5', 0 -> '0'."""
    if line == 0:
        return "0"
    text = f"{line:+.2f}".rstrip("0").rstrip(".")
    return text


def is_quarter_line(line: float) -> bool:
    return abs(abs(line * 4) % 2 - 1) < 1e-9


def split_line(line: float) -> tuple[float, float] | None:
    """Quarter line as its two half-stake lines: -0.25 -> (0, -0.5); +0.75 -> (0.5, 1)."""
    if not is_quarter_line(line):
        return None
    low, high = line - 0.25, line + 0.25
    return (high, low) if line < 0 else (low, high)


def line_variants(line: float) -> list[str]:
    """Text forms a bookmaker may use for one side's line, for matching on the page."""
    main = format_line(line)
    forms = {main, main.lstrip("+")}
    if line == 0:
        forms |= {"0", "0.0", "+0", "PK", "pk"}
    split = split_line(line)
    if split:
        a, b = (format_line(x) for x in split)
        for sep in (", ", ",", "/", " / ", " , "):
            forms.add(f"{a}{sep}{b}")
            forms.add(f"{a.lstrip('+')}{sep}{b.lstrip('+')}")
            forms.add(f"{a}{sep}{b.lstrip('+-')}")
    return sorted(forms)
