// Asian Handicap market catalogue helpers.
//
// OddsPapi models soccer Asian Handicap as marketType "spreads" with outcomes
// "1" (home, participant1) and "2" (away). Every line has its own marketId,
// and `handicap` is stated from the home side: -0.25 = home -0.25 / away +0.25.
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname } from 'node:path';

export const SOCCER = 10;
export const AH_MARKET_TYPE = 'spreads';
export const PERIODS = { fulltime: 'Full Time', p1: '1st Half' };

export function isAsianHandicap(m) {
  return m.sportId === SOCCER && m.marketType === AH_MARKET_TYPE && m.period in PERIODS
    && !m.playerProp && (m.outcomes?.length ?? 0) === 2;
}

/** Catalogue (GET /v4/markets) -> sorted list of {marketId, period, handicap, homeOutcomeId, awayOutcomeId, marketName}. */
export function parseAhMarkets(catalogue) {
  const out = [];
  for (const m of catalogue) {
    if (!isAsianHandicap(m)) continue;
    const byName = Object.fromEntries(m.outcomes.map((o) => [String(o.outcomeName).trim(), o.outcomeId]));
    const [home, away] = '1' in byName && '2' in byName
      ? [byName['1'], byName['2']]
      : [m.outcomes[0].outcomeId, m.outcomes[1].outcomeId]; // unexpected names: catalogue order
    out.push({
      marketId: Number(m.marketId),
      period: m.period,
      handicap: Number(m.handicap ?? 0),
      homeOutcomeId: Number(home),
      awayOutcomeId: Number(away),
      marketName: m.marketName ?? '',
    });
  }
  return out.sort((a, b) => a.period.localeCompare(b.period) || a.handicap - b.handicap);
}

export const sideLine = (m, side) => (side === 'home' ? m.handicap : -m.handicap) || 0;
export const periodLabel = (period) => PERIODS[period] ?? period;

export function saveAhMarkets(markets, path) {
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, JSON.stringify(markets, null, 2));
}

/** -> Map(marketId -> market) */
export function loadAhMarkets(path) {
  return new Map(JSON.parse(readFileSync(path, 'utf8')).map((m) => [m.marketId, m]));
}

/** -0.25 -> "-0.25", 0.5 -> "+0.5", 1 -> "+1", 0 -> "0" */
export function formatLine(line) {
  if (line === 0) return '0';
  const text = String(Math.abs(Number(line.toFixed(2))));
  return (line > 0 ? '+' : '-') + text;
}

export const isQuarterLine = (line) => Math.abs((Math.abs(line * 4) % 2) - 1) < 1e-9;

/** Quarter line as its two half-stake lines: -0.25 -> [0, -0.5]; +0.75 -> [0.5, 1]. */
export function splitLine(line) {
  if (!isQuarterLine(line)) return null;
  const low = line - 0.25;
  const high = line + 0.25;
  return line < 0 ? [high || 0, low] : [low || 0, high];
}

/** Text forms a bookmaker may use for one side's line, for matching on the page. */
export function lineVariants(line) {
  const main = formatLine(line);
  const forms = new Set([main, main.replace(/^\+/, '')]);
  if (line === 0) ['0', '0.0', '+0', 'PK', 'pk'].forEach((f) => forms.add(f));
  const split = splitLine(line);
  if (split) {
    const [a, b] = split.map(formatLine);
    for (const sep of [', ', ',', '/', ' / ']) {
      forms.add(`${a}${sep}${b}`);
      forms.add(`${a.replace(/^\+/, '')}${sep}${b.replace(/^\+/, '')}`);
      // Asian shorthand "-0.5/1" for -0.75 (sign written once). Not for lines
      // starting at 0, where "0/0.5" would read as the other side's line.
      if (a !== '0' && sep.includes('/')) forms.add(`${a}${sep}${b.replace(/^[+-]/, '')}`);
    }
  }
  return [...forms].sort();
}
