// Market discovery: find the Asian Handicap market IDs and check the plan.
//
//   npm run discover                                  (sample: TOURNAMENT_IDS[0] or the busiest league)
//   npm run discover -- --sample-tournament 17
//   npm run discover -- --no-sample --no-participants
//
// Costs about 6 requests of the monthly quota (/account is free):
//   /markets, /bookmakers, /tournaments, /participants, and with the sample
//   /odds-by-tournaments once for the soft and once for the sharp bookmaker.
//
// Writes to scanner/data/: account.json, ah_markets.json, bookmakers.json,
// tournaments_soccer.json, participants_soccer.json, sample_<bookmaker>.json,
// discovery_summary.json
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { parseArgs } from 'node:util';
import { pathToFileURL } from 'node:url';

import { DATA_DIR as DEFAULT_DATA_DIR, loadSettings, requireKey } from './config.js';
import { SOCCER, formatLine, lineVariants, parseAhMarkets, saveAhMarkets, sideLine } from './markets.js';
import { OddsPapiClient, OddsPapiError } from './oddspapiClient.js';

const REQUESTS_NEEDED = 6;

export async function discover({ client, settings, dataDir = DEFAULT_DATA_DIR, sampleTournament, noSample = false,
  noParticipants = false, out = console.log } = {}) {
  const s = settings;
  const save = (name, data) => {
    mkdirSync(dataDir, { recursive: true });
    const path = join(dataDir, name);
    writeFileSync(path, JSON.stringify(data, null, 2));
    return path;
  };
  const summary = {};

  // 1. Plan (free) ----------------------------------------------------------
  const account = await client.account();
  const { api_key: _omit, ...redacted } = account; // never write the key to disk
  save('account.json', redacted);
  const subs = account.subscriptions ?? [];
  const current = subs.find((x) => x.subscription_id === account.current_subscription_id)
    ?? subs.find((x) => x.is_active) ?? subs[0] ?? {};
  const books = current.bookmakers ?? {};
  const limit = current.request_limit;
  const used = current.request_count;
  const remaining = Number.isInteger(limit) && Number.isInteger(used) ? limit - used : null;
  out('\n== Plan (GET /v4/account, free)');
  out(`  active: ${current.is_active}  valid until: ${current.valid_until ?? '-'}`);
  out(`  requests used: ${used} of ${limit}  -> remaining: ${remaining}`);
  out(`  sports: ${JSON.stringify(current.sport_ids)}`);
  for (const slug of [s.sharpBookmaker, s.softBookmaker]) {
    const status = slug in books ? 'included' : Object.keys(books).length ? 'NOT in plan' : 'plan lists no bookmakers';
    out(`  ${slug}: ${status}`);
  }
  if (current.sport_ids?.length && !current.sport_ids.includes(SOCCER)) out('  WARNING: soccer (sportId 10) is not in this plan');
  summary.plan = { remaining, bookmakers: Object.keys(books), sportIds: current.sport_ids };

  const needed = REQUESTS_NEEDED - (noSample ? 2 : 0) - (noParticipants ? 1 : 0);
  if (remaining !== null && remaining < needed) {
    out(`\nOnly ${remaining} requests left; discovery needs ${needed}. Stopping.`);
    save('discovery_summary.json', summary);
    return { code: 2, summary };
  }

  // 2. Asian Handicap markets ------------------------------------------------
  const catalogue = await client.markets('en');
  const ah = parseAhMarkets(catalogue);
  const ahById = new Map(ah.map((m) => [m.marketId, m]));
  const ahPath = join(dataDir, 'ah_markets.json');
  saveAhMarkets(ah, ahPath);
  const count = (p) => ah.filter((m) => m.period === p).length;
  out('\n== Asian Handicap markets (GET /v4/markets)');
  out(`  catalogue: ${catalogue.length} markets; soccer AH: ${ah.length} (fulltime ${count('fulltime')}, 1st half ${count('p1')})`);
  for (const period of ['fulltime', 'p1']) {
    const lines = ah.filter((m) => m.period === period && Math.abs(m.handicap) <= 1.5);
    out(`  ${period} (home line=marketId): ${lines.map((m) => `${formatLine(m.handicap)}=${m.marketId}`).join(', ') || 'none'}`);
  }
  out(`  saved ${ahPath}`);
  summary.ahMarkets = ah.length;

  // 3. Bookmakers -------------------------------------------------------------
  const bookList = await client.bookmakers();
  save('bookmakers.json', bookList);
  out('\n== Bookmakers (GET /v4/bookmakers)');
  summary.bookmakers = {};
  for (const slug of [s.sharpBookmaker, s.softBookmaker]) {
    const entry = bookList.find((b) => b.slug === slug);
    summary.bookmakers[slug] = Boolean(entry);
    if (entry) {
      out(`  ${slug}: found (${entry.bookmakerName}, live odds ${entry.liveOdds}${entry.cloneOf ? `, clone of ${entry.cloneOf}` : ''})`);
    } else {
      const similar = bookList.map((b) => b.slug).filter((x) => x.includes(slug.split('+')[0].slice(0, 4)));
      out(`  ${slug}: NOT FOUND. Similar slugs: ${similar.slice(0, 10).join(', ')}`);
    }
  }

  // 4. Tournaments ------------------------------------------------------------
  const tournaments = await client.tournaments(SOCCER, 'en');
  save('tournaments_soccer.json', tournaments);
  const busiest = [...tournaments].sort((a, b) =>
    ((b.upcomingFixtures ?? 0) + (b.futureFixtures ?? 0)) - ((a.upcomingFixtures ?? 0) + (a.futureFixtures ?? 0)));
  out('\n== Soccer tournaments (GET /v4/tournaments)');
  out(`  ${tournaments.length} tournaments. Busiest:`);
  for (const t of busiest.slice(0, 15)) {
    out(`  ${String(t.tournamentId).padStart(7)}  ${t.categoryName ?? ''} - ${t.tournamentName ?? ''}  (next 24h: ${t.upcomingFixtures}, later: ${t.futureFixtures})`);
  }

  // 5. Team names ---------------------------------------------------------------
  if (!noParticipants) {
    const participants = await client.participants(SOCCER, 'en');
    const p = save('participants_soccer.json', participants);
    out(`\n== Participants (GET /v4/participants): ${Object.keys(participants).length} soccer teams, saved ${p}`);
  }

  // 6. Odds sample ----------------------------------------------------------------
  if (!noSample && ah.length) {
    let tid = sampleTournament ?? s.tournamentIds[0];
    if (!tid && busiest.length) {
      tid = busiest[0].tournamentId;
      out(`\nNo TOURNAMENT_IDS set; sampling the busiest tournament, ${tid}.`);
    }
    summary.sampleTournament = tid;
    summary.samples = {};
    for (const slug of [s.softBookmaker, s.sharpBookmaker]) {
      summary.samples[slug] = await sampleOdds(client, tid, slug, ahById, save, out);
    }
    const soft = summary.samples[s.softBookmaker];
    const sharp = summary.samples[s.sharpBookmaker];
    const common = soft.ahMarketIds.filter((id) => sharp.ahMarketIds.includes(id));
    summary.commonAhMarketIds = common;
    out('\n== Comparison');
    out(`  AH lines priced by both ${s.softBookmaker} and ${s.sharpBookmaker}: ${common.length}`);
    const ex = soft.example;
    if (ex) {
      const m = ahById.get(ex.marketId);
      const side = ex.outcomeId === m.homeOutcomeId ? 'home' : 'away';
      const line = sideLine(m, side);
      out(`  line text the executor will look for (${side} ${formatLine(line)}): ${lineVariants(line).join(' | ')}`);
    }
  }

  const path = save('discovery_summary.json', summary);
  out(`\nDone. Summary saved to ${path}`);
  return { code: 0, summary };
}

async function sampleOdds(client, tournamentId, slug, ahById, save, out) {
  let fixtures = await client.oddsByTournaments([tournamentId], slug);
  save(`sample_${slug.replace('+', '_plus_')}.json`, fixtures);
  if (!Array.isArray(fixtures)) fixtures = [fixtures];

  const counts = new Map();
  let ahFixtures = 0;
  let example = null;
  for (const fx of fixtures) {
    const book = fx.bookmakerOdds?.[slug];
    if (!book) continue;
    const ahHere = Object.keys(book.markets ?? {}).filter((id) => ahById.has(Number(id)));
    if (ahHere.length) ahFixtures += 1;
    for (const id of ahHere) {
      counts.set(Number(id), (counts.get(Number(id)) ?? 0) + 1);
      if (!example) {
        const market = book.markets[id];
        const [outcomeId, outcome] = Object.entries(market.outcomes)[0];
        const price = outcome.players['0'] ?? Object.values(outcome.players)[0];
        example = {
          fixtureId: fx.fixtureId,
          startTime: fx.startTime,
          statusId: fx.statusId,
          participants: [fx.participant1Id, fx.participant2Id],
          bookmakerFixtureId: book.bookmakerFixtureId,
          fixturePath: book.fixturePath,
          marketId: Number(id),
          bookmakerMarketId: market.bookmakerMarketId,
          marketActive: market.marketActive,
          outcomeId: Number(outcomeId),
          bookmakerOutcomeId: price.bookmakerOutcomeId,
          betslip: price.betslip,
          price: price.price,
          active: price.active,
          limit: price.limit,
          changedAt: price.changedAt,
          bookmakerChangedAt: price.bookmakerChangedAt,
        };
      }
    }
  }

  out(`\n== Sample odds: ${slug}, tournament ${tournamentId} (GET /v4/odds-by-tournaments)`);
  out(`  fixtures returned: ${fixtures.length}; with Asian Handicap: ${ahFixtures}`);
  const ids = [...counts.keys()].sort((a, b) => {
    const ma = ahById.get(a);
    const mb = ahById.get(b);
    return ma.period.localeCompare(mb.period) || ma.handicap - mb.handicap;
  });
  if (ids.length) out(`  AH lines priced: ${ids.map((id) => `${ahById.get(id).period}:${formatLine(ahById.get(id).handicap)}`).join(', ')}`);
  if (example) {
    out('  example price:');
    for (const [k, v] of Object.entries(example)) out(`    ${k}: ${JSON.stringify(v)}`);
  } else {
    out('  no Asian Handicap prices in this tournament for this bookmaker');
  }
  return { fixtures: fixtures.length, fixturesWithAH: ahFixtures, ahMarketIds: ids, example };
}

// -- CLI ---------------------------------------------------------------------
async function cli() {
  const { values } = parseArgs({
    options: {
      'sample-tournament': { type: 'string' },
      'no-sample': { type: 'boolean', default: false },
      'no-participants': { type: 'boolean', default: false },
    },
  });
  const settings = loadSettings();
  requireKey(settings);
  const client = new OddsPapiClient(settings.apiKey);
  try {
    const { code } = await discover({
      client,
      settings,
      sampleTournament: values['sample-tournament'] ? Number(values['sample-tournament']) : undefined,
      noSample: values['no-sample'],
      noParticipants: values['no-participants'],
    });
    process.exitCode = code;
  } catch (err) {
    if (err instanceof OddsPapiError) {
      console.error(`\nOddsPapi error: ${err.message}`);
      process.exitCode = 1;
    } else {
      throw err;
    }
  }
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) await cli();
