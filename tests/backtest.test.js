import { test } from 'node:test';
import assert from 'node:assert/strict';

import { replayMarket } from '../scanner/backtest.js';
import { TaxModel } from '../scanner/evmath.js';

const market = { marketId: 1068, period: 'fulltime', handicap: -0.25, homeOutcomeId: 1068, awayOutcomeId: 1069, marketName: 'AH' };
const fixture = { fixtureId: 'f1', startTime: '2026-11-01T15:00:00Z', trueStartTime: null, tournamentId: 17,
  participant1Name: 'Home', participant2Name: 'Away' };
const e = (createdAt, price, active = true) => ({ createdAt, price, active });

function history(softHome) {
  const sharp = {
    1068: { players: { 0: [e('2026-11-01T12:00:00Z', 1.95), e('2026-11-01T14:00:00Z', 1.9)] } },
    1069: { players: { 0: [e('2026-11-01T12:00:00Z', 1.95), e('2026-11-01T14:00:00Z', 2.0)] } },
  };
  const soft = { 1068: { players: { 0: softHome } }, 1069: { players: { 0: [e('2026-11-01T12:00:00Z', 1.8)] } } };
  return { bookmakers: { 'pinnacle+30': { markets: { 1068: { outcomes: sharp } } }, betika: { markets: { 1068: { outcomes: soft } } } } };
}
const run = (h, tax, minEv = 0.03) =>
  replayMarket({ history: h, fixture, market, sharp: 'pinnacle+30', soft: 'betika', tax, scenario: 's', minEv });

test('finds the +EV window, its length and closing-line value', () => {
  // Betika home 2.10 from 12:00, cut to 1.85 at 13:00; Pinnacle fair home 2.00, shortening at 14:00.
  const opps = run(history([e('2026-11-01T12:00:00Z', 2.1), e('2026-11-01T13:00:00Z', 1.85)]), new TaxModel());
  assert.equal(opps.length, 1);
  const o = opps[0];
  assert.equal(o.side, 'home');
  assert.equal(o.line, '-0.25');
  assert.equal(o.durationSec, 3600);
  assert.equal(o.bestEvPct, 5);
  assert.ok(o.closingFairOdds < 2 && o.clvPct > 5);
});

test('20% withholding tax removes a 5% edge', () => {
  assert.deepEqual(run(history([e('2026-11-01T12:00:00Z', 2.1)]), new TaxModel({ whtRate: 0.2 })), []);
});

test('prices after kick-off are ignored', () => {
  assert.deepEqual(run(history([e('2026-11-01T15:30:00Z', 3.0)]), new TaxModel()), []);
});
