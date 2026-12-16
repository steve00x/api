"""Shared pricing maths: devig, Kenyan tax, EV and minimum acceptable odds.

Used by the backtest and the live scanner, so both make the same decisions.

Tax model (per unit of stake S):
  * Excise duty is taken from the stake before it is placed:
        net stake = S / (1 + excise_rate)
    (check on the Betika betslip how it shows "stake after tax"; if Betika
    instead takes a flat percentage, set EXCISE_RATE to r / (1 - r)).
  * Withholding tax is taken from net winnings (payout minus net stake).
  So a full win at decimal odds o returns
        S * k * (1 + (o - 1) * (1 - wht)),     k = 1 / (1 + excise)
  and the "effective odds" are k * (1 + (o - 1) * (1 - wht)).

EV is estimated as effective_odds * fair_probability - 1, where the fair
probability comes from Pinnacle's two Asian Handicap prices. On lines that can
push (0, -1, -0.25 ...), this is the usual approximation: the size of the EV is
slightly overstated, and with excise a push also loses the excise part.
"""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class TaxModel:
    wht_rate: float = 0.0
    excise_rate: float = 0.0

    @property
    def stake_factor(self) -> float:
        return 1.0 / (1.0 + self.excise_rate)

    def effective_odds(self, odds: float) -> float:
        return self.stake_factor * (1.0 + (odds - 1.0) * (1.0 - self.wht_rate))

    def describe(self) -> str:
        parts = []
        parts.append(f"WHT {self.wht_rate:.0%}" if self.wht_rate else "no WHT")
        parts.append(f"excise {self.excise_rate:.1%}" if self.excise_rate else "no excise")
        return ", ".join(parts)


NO_TAX = TaxModel()


def devig_two_way(odds_a: float, odds_b: float) -> tuple[float, float]:
    """Multiplicative devig: each implied probability divided by the overround."""
    if odds_a <= 1.0 or odds_b <= 1.0:
        raise ValueError(f"invalid odds {odds_a}, {odds_b}")
    imp_a, imp_b = 1.0 / odds_a, 1.0 / odds_b
    total = imp_a + imp_b
    return imp_a / total, imp_b / total


def expected_value(soft_odds: float, fair_prob: float, tax: TaxModel = NO_TAX) -> float:
    """EV per unit staked (0.03 = +3%)."""
    return tax.effective_odds(soft_odds) * fair_prob - 1.0


def min_acceptable_odds(fair_prob: float, min_ev: float, tax: TaxModel = NO_TAX) -> float:
    """Lowest soft decimal odds that still give at least `min_ev` (0.01 = +1%).

    Rounded up to 2 decimals so the bound is never looser than asked.
    """
    if not 0.0 < fair_prob < 1.0:
        raise ValueError(f"fair probability out of range: {fair_prob}")
    if tax.wht_rate >= 1.0:
        raise ValueError("wht_rate must be below 1")
    needed_effective = (1.0 + min_ev) / fair_prob
    odds = 1.0 + (needed_effective / tax.stake_factor - 1.0) / (1.0 - tax.wht_rate)
    return math.ceil(odds * 100 - 1e-9) / 100
