// Backtest: replay free historical odds to see if Betika had +EV Asian Handicap prices.
//
//   npm run backtest                                   (TOURNAMENT_IDS, last 14 days)
//   npm run backtest -- --tournaments 17,8 --days 21 --max-fixtures 80
//   npm run backtest -- --excise 0,0.125,0.15          (compare excise rates)
//
// Quota: 1 request per tournament (GET /v4/fixtures lists finished matches).
// GET /v4/historical-odds is free (one call every 3 s); responses are cached in
// scanner/data/history/, so re-running with other settings costs nothing.
//
// For every finished fixture it rebuilds both bookmakers' price timelines for
// each Asian Handicap line and steps through every price change before
// kick-off. At each moment it devigs Pinnacle's two prices, applies the tax to
// Betika's price and records the periods where EV >= --min-ev. Each period
// ("opportunity") gets its best EV, how long it lasted, and the closing-line
// value: EV measured against Pinnacle's last price before kick-off.
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { parseArgs } from 'node:util';
import { pathToFileURL } from 'node:url';

import { DATA_DIR as DEFAULT_DATA_DIR, loadSettings, requireKey } from './config.js';
import { TaxModel, devigTwoWay, expectedValue } from './evmath.js';
import { formatLine, loadAhMarkets, parseAhMarkets, saveAhMarkets, sideLine } from './markets.js';
import { OddsPapiClient, OddsPapiError } from './oddspapiClient.js';

const ts = (iso) => Date.parse(iso);

// -- Timelines ----------------------------------------------------------------
/** Price history of one outcome at one bookmaker, oldest first. */
class Series {
  constructor(entries = []) {
    this.rows = entries
      .filter((e) => e.price != null && e.createdAt)
      .map((e) => ({ t: ts(e.createdAt), price: Number(e.price), active: e.active !== false }))
      .sort((a, b) => a.t - b.t);
  }

  get empty() { return this.rows.length === 0; }

  /** Latest entry at or before time t. */
  at(t) {
    let lo = 0;
    let hi = this.rows.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (this.rows[mid].t <= t) lo = mid + 1; else hi = mid;
    }
    return lo ? this.rows[lo - 1] : null;
  }
}

function outcomeSeries(history, slug, marketId, outcomeId) {
  const entries = history?.bookmakers?.[slug]?.markets?.[String(marketId)]?.outcomes?.[String(outcomeId)]?.players?.['0'];
  return new Series(Array.isArray(entries) ? entries : []);
}

// -- Replay -------------------------------------------------------------------
export function replayMarket({ history, fixture, market: m, sharp, soft, tax, scenario, minEv, sharpSettleSec = 0 }) {
  const sHome = outcomeSeries(history, sharp, m.marketId, m.homeOutcomeId);
  const sAway = outcomeSeries(history, sharp, m.marketId, m.awayOutcomeId);
  const bHome = outcomeSeries(history, soft, m.marketId, m.homeOutcomeId);
  const bAway = outcomeSeries(history, soft, m.marketId, m.awayOutcomeId);
  if (sHome.empty || sAway.empty || (bHome.empty && bAway.empty)) return [];

  const kickoff = ts(fixture.trueStartTime || fixture.startTime);
  const times = [...new Set([sHome, sAway, bHome, bAway].flatMap((s) => s.rows.map((r) => r.t)))]
    .filter((t) => t < kickoff)
    .sort((a, b) => a - b);
  if (!times.length) return [];

  const fairAt = (t) => {
    const h = sHome.at(t);
    const a = sAway.at(t);
    if (!h || !a || !h.active || !a.active) return null;
    const [pHome, pAway] = devigTwoWay(h.price, a.price);
    return { pHome, pAway, lastChange: Math.max(h.t, a.t) };
  };
  const closing = fairAt(kickoff - 1);
  const match = `${fixture.participant1Name ?? fixture.participant1Id} v ${fixture.participant2Name ?? fixture.participant2Id}`;

  const found = [];
  for (const [side, series] of [['home', bHome], ['away', bAway]]) {
    if (series.empty) continue;
    let open = null;
    for (const t of [...times, kickoff]) {
      let ev = null;
      let cur = null;
      if (t < kickoff) {
        const fair = fairAt(t);
        const price = series.at(t);
        // A sharp price that just moved may not be settled yet; optionally skip it.
        if (fair && price?.active && (t - fair.lastChange) / 1000 >= sharpSettleSec) {
          const p = side === 'home' ? fair.pHome : fair.pAway;
          ev = expectedValue(price.price, p, tax);
          cur = { odds: price.price, p };
        }
      }
      if (ev !== null && ev >= minEv) {
        if (!open) open = { start: t, best: ev, ...cur };
        else if (ev > open.best) Object.assign(open, { best: ev, ...cur });
      } else if (open) {
        let clvPct = null;
        let closingFairOdds = null;
        if (closing) {
          const pClose = side === 'home' ? closing.pHome : closing.pAway;
          closingFairOdds = round(1 / pClose, 3);
          clvPct = round(expectedValue(open.odds, pClose, tax) * 100, 2);
        }
        found.push({
          scenario,
          fixtureId: fixture.fixtureId,
          match,
          tournamentId: fixture.tournamentId,
          marketId: m.marketId,
          period: m.period,
          side,
          line: formatLine(sideLine(m, side)),
          openedAt: new Date(open.start).toISOString(),
          minutesBeforeKickoff: round((kickoff - open.start) / 60000, 1),
          durationSec: round((t - open.start) / 1000, 1),
          softOdds: open.odds,
          fairOdds: round(1 / open.p, 3),
          bestEvPct: round(open.best * 100, 2),
          closingFairOdds,
          clvPct,
        });
        open = null;
      }
    }
  }
  return found;
}

const round = (x, d) => Math.round(x * 10 ** d) / 10 ** d;
const mean = (xs) => xs.reduce((a, b) => a + b, 0) / xs.length;
const median = (xs) => {
  const s = [...xs].sort((a, b) => a - b);
  const mid = s.length >> 1;
  return s.length % 2 ? s[mid] : (s[mid - 1] + s[mid]) / 2;
};

export function summarise(opps, fixturesReplayed) {
  if (!opps.length) return { opportunities: 0, fixturesReplayed, fixturesWithOpp: 0 };
  const durs = opps.map((o) => o.durationSec);
  const clvs = opps.map((o) => o.clvPct).filter((c) => c !== null);
  return {
    opportunities: opps.length,
    fixturesReplayed,
    fixturesWithOpp: new Set(opps.map((o) => o.fixtureId)).size,
    perFixture: round(opps.length / Math.max(fixturesReplayed, 1), 2),
    avgBestEvPct: round(mean(opps.map((o) => o.bestEvPct)), 2),
    medianDurationSec: round(median(durs), 1),
    lasting60sPlus: durs.filter((d) => d >= 60).length,
    lasting5minPlus: durs.filter((d) => d >= 300).length,
    avgClvPct: clvs.length ? round(mean(clvs), 2) : null,
    positiveClvShare: clvs.length ? round(clvs.filter((c) => c > 0).length / clvs.length, 2) : null,
    fulltime: opps.filter((o) => o.period === 'fulltime').length,
    firstHalf: opps.filter((o) => o.period === 'p1').length,
  };
}

function toCsv(rows) {
  if (!rows.length) return '';
  const cols = Object.keys(rows[0]);
  const esc = (v) => (v === null || v === undefined ? '' : /[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v));
  return [cols.join(','), ...rows.map((r) => cols.map((c) => esc(r[c])).join(','))].join('\n') + '\n';
}

// -- Run ----------------------------------------------------------------------
export async function runBacktest({ client, settings: s, dataDir = DEFAULT_DATA_DIR, tournaments, days = 14,
  maxFixtures = 60, minEvPercent, exciseRates, sharpSettleSec = 0, out = console.log } = {}) {
  const tids = tournaments?.length ? tournaments : s.tournamentIds;
  if (!tids.length) throw new Error('No tournaments: set TOURNAMENT_IDS in .env or pass --tournaments');
  const minEv = (minEvPercent ?? s.minEvPercent) / 100;
  const historyDir = join(dataDir, 'history');
  mkdirSync(historyDir, { recursive: true });

  // Tax scenarios
  const wht = s.whtEnabled ? s.whtRate : 0;
  const pct = (x, d = 0) => `${(x * 100).toFixed(d)}%`;
  const scenarios = { 'no tax': new TaxModel() };
  if (wht) scenarios[`WHT ${pct(wht)}`] = new TaxModel({ whtRate: wht });
  for (const e of [...new Set(exciseRates ?? [0, s.exciseRate])]) {
    if (e) scenarios[`WHT ${pct(wht)} + excise ${pct(e, 1)}`] = new TaxModel({ whtRate: wht, exciseRate: e });
  }

  // Market catalogue
  const ahPath = join(dataDir, 'ah_markets.json');
  if (!existsSync(ahPath)) {
    out('ah_markets.json missing, fetching /v4/markets (1 request)');
    saveAhMarkets(parseAhMarkets(await client.markets('en')), ahPath);
  }
  const ah = loadAhMarkets(ahPath);

  // Finished fixtures (1 request per tournament, cached per day)
  const now = new Date();
  const iso = (d) => d.toISOString().replace(/\.\d{3}Z$/, 'Z');
  let fixtures = [];
  for (const tid of tids) {
    const cache = join(dataDir, 'fixtures', `${tid}_${days}d_${iso(now).slice(0, 10)}.json`);
    let got;
    if (existsSync(cache)) {
      got = JSON.parse(readFileSync(cache, 'utf8'));
    } else {
      try {
        got = await client.fixtures({ tournamentId: tid, statusId: 2, from: iso(new Date(now - days * 864e5)), to: iso(now) });
      } catch (err) {
        if (!(err instanceof OddsPapiError)) throw err;
        out(`tournament ${tid}: ${err.message}`);
        continue;
      }
      mkdirSync(join(dataDir, 'fixtures'), { recursive: true });
      writeFileSync(cache, JSON.stringify(got));
    }
    out(`tournament ${tid}: ${got.length} finished fixtures in the last ${days} days`);
    fixtures.push(...got);
  }
  fixtures.sort((a, b) => String(b.startTime).localeCompare(String(a.startTime)));
  fixtures = fixtures.slice(0, maxFixtures);
  out(`replaying ${fixtures.length} fixtures (historical odds are free, about 3 s each when not cached)`);

  // Replay
  const books = `${s.sharpBookmaker},${s.softBookmaker}`;
  const opps = [];
  const softLines = [];
  let replayed = 0;
  let noSoft = 0;
  for (const [i, fx] of fixtures.entries()) {
    const path = join(historyDir, `${fx.fixtureId}__${books.replace(/\+/g, '_plus_').replace(/,/g, '_')}.json`);
    let history;
    if (existsSync(path)) {
      history = JSON.parse(readFileSync(path, 'utf8'));
    } else {
      try {
        history = await client.historicalOdds(fx.fixtureId, books);
      } catch (err) {
        if (!(err instanceof OddsPapiError)) throw err;
        out(`  ${fx.fixtureId}: ${err.message}`);
        continue;
      }
      writeFileSync(path, JSON.stringify(history));
    }
    const covered = Object.keys(history?.bookmakers?.[s.softBookmaker]?.markets ?? {})
      .map(Number).filter((id) => ah.has(id));
    if (!covered.length) { noSoft += 1; continue; }
    replayed += 1;
    softLines.push(covered.length);
    for (const id of covered) {
      for (const [name, tax] of Object.entries(scenarios)) {
        opps.push(...replayMarket({ history, fixture: fx, market: ah.get(id), sharp: s.sharpBookmaker,
          soft: s.softBookmaker, tax, scenario: name, minEv, sharpSettleSec }));
      }
    }
    if ((i + 1) % 10 === 0) out(`  ${i + 1}/${fixtures.length} done`);
  }

  out('\n== Coverage');
  out(`  fixtures with ${s.softBookmaker} AH prices: ${replayed}; without: ${noSoft}`);
  if (softLines.length) out(`  AH lines per fixture at ${s.softBookmaker}: avg ${mean(softLines).toFixed(1)}`);

  out(`\n== Opportunities with EV >= ${pct(minEv, 1)} before kick-off`);
  const report = {
    settings: { tournaments: tids, days, minEvPct: minEv * 100, sharp: s.sharpBookmaker, soft: s.softBookmaker, sharpSettleSec },
    coverage: { fixturesWithSoftAH: replayed, fixturesWithoutSoftAH: noSoft },
    scenarios: {},
  };
  for (const name of Object.keys(scenarios)) {
    const summ = summarise(opps.filter((o) => o.scenario === name), replayed);
    report.scenarios[name] = summ;
    out(`  [${name}]`);
    for (const [k, v] of Object.entries(summ)) out(`     ${k}: ${v}`);
  }

  writeFileSync(join(dataDir, 'backtest_report.json'), JSON.stringify(report, null, 2));
  writeFileSync(join(dataDir, 'backtest_opportunities.csv'), toCsv(opps));
  out(`\nSaved ${join(dataDir, 'backtest_report.json')} and backtest_opportunities.csv`);
  return report;
}

// -- CLI ------------------------------------------------------------------------
async function cli() {
  const { values } = parseArgs({
    options: {
      tournaments: { type: 'string' },
      days: { type: 'string', default: '14' },
      'max-fixtures': { type: 'string', default: '60' },
      'min-ev': { type: 'string' },
      excise: { type: 'string' },
      'sharp-settle': { type: 'string', default: '0' },
    },
  });
  const settings = loadSettings();
  requireKey(settings);
  const list = (v) => (v ? v.split(',').map((x) => Number(x.trim())) : undefined);
  await runBacktest({
    client: new OddsPapiClient(settings.apiKey),
    settings,
    tournaments: list(values.tournaments),
    days: Number(values.days),
    maxFixtures: Number(values['max-fixtures']),
    minEvPercent: values['min-ev'] !== undefined ? Number(values['min-ev']) : undefined,
    exciseRates: list(values.excise),
    sharpSettleSec: Number(values['sharp-settle']),
  });
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    await cli();
  } catch (err) {
    console.error(err instanceof OddsPapiError ? `OddsPapi error: ${err.message}` : err);
    process.exitCode = 1;
  }
}
