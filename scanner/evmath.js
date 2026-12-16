// Shared pricing maths: devig, Kenyan tax, EV and minimum acceptable odds.
// Used by the backtest and the live scanner, so both make the same decisions.
//
// Tax model (per unit of stake S):
//  * Excise duty is taken from the stake before it is placed:
//        net stake = S / (1 + exciseRate)
//    Check on the Betika betslip how "stake after tax" is shown. If Betika
//    takes a flat percentage r instead, set EXCISE_RATE to r / (1 - r).
//  * Withholding tax is taken from net winnings (payout minus net stake).
//  So a full win at decimal odds o returns S * k * (1 + (o - 1) * (1 - wht)),
//  with k = 1 / (1 + excise); that factor is the "effective odds".
//
// EV = effectiveOdds * fairProbability - 1, with the fair probability from
// Pinnacle's two Asian Handicap prices. On lines that can push (0, -1,
// -0.25 ...) this is the usual approximation: the EV size is slightly
// overstated, and with excise a push also loses the excise part.

export class TaxModel {
  constructor({ whtRate = 0, exciseRate = 0 } = {}) {
    if (whtRate < 0 || whtRate >= 1) throw new Error('whtRate must be in [0, 1)');
    if (exciseRate < 0) throw new Error('exciseRate must be >= 0');
    this.whtRate = whtRate;
    this.exciseRate = exciseRate;
  }

  get stakeFactor() {
    return 1 / (1 + this.exciseRate);
  }

  effectiveOdds(odds) {
    return this.stakeFactor * (1 + (odds - 1) * (1 - this.whtRate));
  }

  describe() {
    return [
      this.whtRate ? `WHT ${(this.whtRate * 100).toFixed(0)}%` : 'no WHT',
      this.exciseRate ? `excise ${(this.exciseRate * 100).toFixed(1)}%` : 'no excise',
    ].join(', ');
  }
}

export const NO_TAX = new TaxModel();

/** Multiplicative devig: each implied probability divided by the overround. */
export function devigTwoWay(oddsA, oddsB) {
  if (!(oddsA > 1) || !(oddsB > 1)) throw new Error(`invalid odds ${oddsA}, ${oddsB}`);
  const a = 1 / oddsA;
  const b = 1 / oddsB;
  const total = a + b;
  return [a / total, b / total];
}

/** EV per unit staked (0.03 = +3%). */
export function expectedValue(softOdds, fairProb, tax = NO_TAX) {
  return tax.effectiveOdds(softOdds) * fairProb - 1;
}

/** Lowest soft decimal odds that still give at least minEv (0.01 = +1%), rounded up to 2 decimals. */
export function minAcceptableOdds(fairProb, minEv, tax = NO_TAX) {
  if (!(fairProb > 0 && fairProb < 1)) throw new Error(`fair probability out of range: ${fairProb}`);
  const neededEffective = (1 + minEv) / fairProb;
  const odds = 1 + (neededEffective / tax.stakeFactor - 1) / (1 - tax.whtRate);
  return Math.ceil(odds * 100 - 1e-9) / 100;
}
