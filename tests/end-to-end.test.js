// Discovery and backtest against a fake OddsPapi API (no network, no quota).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, mkdtempSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import { runBacktest } from '../scanner/backtest.js';
import { discover } from '../scanner/discoverMarkets.js';
import { TaxModel } from '../scanner/evmath.js';
import { OddsPapiClient, QuotaExceeded } from '../scanner/oddspapiClient.js';

const MARKETS = [
  { marketId: 1068, marketLength: 2, marketName: 'Asian Handicap -0.25', playerProp: false, sportId: 10, handicap: -0.25,
    period: 'fulltime', marketType: 'spreads', outcomes: [{ outcomeId: 1068, outcomeName: '1' }, { outcomeId: 1069, outcomeName: '2' }] },
  { marketId: 101, marketLength: 3, marketName: 'Full Time Result', playerProp: false, sportId: 10, handicap: 0,
    period: 'fulltime', marketType: '1x2',
    outcomes: [{ outcomeId: 101, outcomeName: '1' }, { outcomeId: 102, outcomeName: 'X' }, { outcomeId: 103, outcomeName: '2' }] },
];
const price = (p) => ({ players: { 0: { active: true, betslip: null, bookmakerOutcomeId: 'x', price: p,
  changedAt: '2026-12-16T10:00:00Z', bookmakerChangedAt: null, limit: null } } });
const oddsFixture = (slug) => ({ fixtureId: 'id1', statusId: 0, startTime: '2026-12-20T15:00:00Z', tournamentId: 17,
  participant1Id: 1, participant2Id: 2,
  bookmakerOdds: { [slug]: { bookmakerIsActive: true, suspended: false, bookmakerFixtureId: 'B1',
    fixturePath: 'https://www.betika.com/en-ke/m/1',
    markets: { 1068: { bookmakerMarketId: 'AH-0.25', marketActive: true, outcomes: { 1068: price(2.1), 1069: price(1.8) } } } } } });
const hist = (p) => ({ players: { 0: [{ createdAt: '2026-12-01T12:00:00+00:00', price: p, active: true }] } });
const HISTORY = { fixtureId: 'id9', bookmakers: {
  'pinnacle+30': { markets: { 1068: { outcomes: { 1068: hist(1.95), 1069: hist(1.95) } } } },
  betika: { markets: { 1068: { outcomes: { 1068: hist(2.15), 1069: hist(1.75) } } } } } };

const json = (status, body) => new Response(JSON.stringify(body), { status });
const calls = [];
async function fakeFetch(url) {
  const u = new URL(url);
  const q = u.searchParams;
  calls.push(u.pathname + u.search);
  assert.equal(q.get('apiKey'), 'test-key');
  const p = u.pathname;
  if (p.endsWith('/account')) {
    return json(200, { api_key: 'test-key', current_subscription_id: 's1', subscriptions: [{ subscription_id: 's1',
      is_active: true, request_limit: 250, request_count: 10, sport_ids: [10], bookmakers: { 'pinnacle+30': {}, betika: {} } }] });
  }
  if (p.endsWith('/markets')) return json(200, MARKETS);
  if (p.endsWith('/bookmakers')) return json(200, [{ bookmakerName: 'Pinnacle', slug: 'pinnacle+30', liveOdds: false, cloneOf: null },
    { bookmakerName: 'Betika KE', slug: 'betika', liveOdds: false, cloneOf: null }]);
  if (p.endsWith('/tournaments')) return json(200, [{ tournamentId: 17, tournamentName: 'Premier League', categoryName: 'England', upcomingFixtures: 4, futureFixtures: 6 }]);
  if (p.endsWith('/participants')) return json(200, { 1: 'Arsenal', 2: 'Chelsea' });
  if (p.endsWith('/odds-by-tournaments')) return json(200, [oddsFixture(q.get('bookmaker'))]);
  if (p.endsWith('/fixtures')) {
    assert.equal(q.get('statusId'), '2');
    return json(200, [{ fixtureId: 'id9', tournamentId: 17, statusId: 2, startTime: '2026-12-01T15:00:00Z', trueStartTime: null,
      participant1Name: 'Arsenal', participant2Name: 'Chelsea' }]);
  }
  if (p.endsWith('/historical-odds')) {
    assert.equal(q.get('bookmakers'), 'pinnacle+30,betika');
    return json(200, HISTORY);
  }
  return json(404, { error: { code: 'NOT_FOUND' } });
}

const settings = { apiKey: 'test-key', sharpBookmaker: 'pinnacle+30', softBookmaker: 'betika', tournamentIds: [17],
  minEvPercent: 3, whtEnabled: true, whtRate: 0.2, exciseRate: 0, tax: new TaxModel({ whtRate: 0.2 }) };
const quiet = () => {};
const client = () => new OddsPapiClient('test-key', { fetchImpl: fakeFetch, sleep: async () => {}, log: {} });

test('discovery then backtest', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'ahbot-'));
  const lines = [];
  const { code, summary } = await discover({ client: client(), settings, dataDir: dir, out: (l) => lines.push(l) });
  assert.equal(code, 0);
  const text = lines.join('\n');
  assert.match(text, /betika: found/);
  assert.match(text, /soccer AH: 1/);
  assert.deepEqual(summary.commonAhMarketIds, [1068]);
  assert.match(summary.samples.betika.example.fixturePath, /^https:\/\/www\.betika\.com/);
  assert.ok(!readFileSync(join(dir, 'account.json'), 'utf8').includes('api_key'));
  assert.ok(calls.some((c) => c.includes('bookmaker=pinnacle%2B30')), 'plus sign must be encoded');

  const report = await runBacktest({ client: client(), settings, dataDir: dir, exciseRates: [0, 0.125], out: quiet });
  assert.equal(report.scenarios['no tax'].opportunities, 1); // 2.15 vs fair 1.95 = +10%
  assert.equal(report.scenarios['WHT 20%'].opportunities, 0); // after tax 1.92 vs 1.95
  assert.ok(existsSync(join(dir, 'history')));
});

test('client waits retryMs on RATE_LIMITED and stops on REQUEST_LIMIT_EXCEEDED', async () => {
  let n = 0;
  const waits = [];
  const c = new OddsPapiClient('k', { log: {}, sleep: async (s) => waits.push(s), fetchImpl: async (url) => {
    n += 1;
    if (n === 1) return json(429, { error: { code: 'RATE_LIMITED', retryMs: 300 } });
    if (String(url).includes('/account')) return json(429, { error: { code: 'REQUEST_LIMIT_EXCEEDED' } });
    return json(200, []);
  } });
  assert.deepEqual(await c.oddsByTournaments([17, 8], 'pinnacle+30'), []);
  assert.equal(waits[0], 0.3);
  await assert.rejects(c.account(), QuotaExceeded);
});
