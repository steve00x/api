# OddsPapi v4: what matters for this bot

Read from the official v4 docs at https://oddspapi.io/docs on 2026-12-16.
(The site at docs.oddspapi.io is the v5 business API: different URLs, keys and formats.)

## Basics
- Base URL `https://api.oddspapi.io/v4`. Key goes in the `apiKey` query parameter only (headers are ignored).
- Soccer is `sportId=10`. League = "tournament", match = "fixture", team = "participant".
- `statusId`: 0 not started (pre-game), 1 live, 2 finished, 3 cancelled.

## Quota and rate limits
- **Free plan: 250 requests per month** (resets 00:00 UTC on the 1st). Paid plans are built per bookmaker and sport.
- Every call uses 1 request, including calls refused with 429 and other errors. Only `/v4/account` is free and never blocked; `/v4/historical-odds` is free but refused once the quota is used up.
- Minimum gap between two calls to the same endpoint: 0.25 s for `/odds` and `/fixture`, 3 s for `/historical-odds`, 0.5 s for everything else. Different endpoints don't affect each other.
- 429 with `error.code = RATE_LIMITED`: wait `error.retryMs`, then retry. 429 with `REQUEST_LIMIT_EXCEEDED`: quota used up, do not retry. No `Retry-After` header.

## Bookmakers
- Pinnacle on self-serve plans is **`pinnacle+30`** (30 s delayed); write `pinnacle%2B30` in a URL. `pinnacle` returns 403.
- **Betika is covered as `betika`** ("Betika KE"): pre-game only, no live. Published delay about 8 s for main lines and up to 60 s for other lines. Listed at $20 in the custom-plan builder; included in the free plan.
- `GET /v4/account` lists the bookmakers and sports the key can use, plus `request_limit` and `request_count`.

## Markets
- Every market is `marketType` + `period` + `handicap` (+ `playerProp`), each with a fixed `marketId` that is the same for every bookmaker. Each handicap line is its own `marketId`.
- **Asian Handicap in soccer is `marketType = "spreads"`**, outcomes `1` / `2`, 49 lines in the catalogue. Example `marketId` 1024.
  - Full Time: `period = "fulltime"`. First half: `period = "p1"`.
- Handicap values are stated from the side of `participant1` (home) and can be negative.
- `GET /v4/markets` returns the whole catalogue: `marketId, marketLength, marketName, playerProp, sportId, handicap, period, marketType, outcomes[{outcomeId, outcomeName}]`.

## Odds
- `GET /v4/odds-by-tournaments?tournamentIds=..&bookmaker=<slug>` takes **exactly one bookmaker** and up to 5 tournament IDs. So one scan of 5 leagues = 2 requests (Pinnacle + Betika).
- `GET /v4/odds?fixtureId=..&bookmakers=a,b` gives several bookmakers for one fixture.
- Path to a price: `bookmakerOdds[slug].markets[marketId].outcomes[outcomeId].players["0"].price` (decimal; American and fractional are always included too).
- Bookmaker level: `bookmakerIsActive`, `suspended`, `bookmakerFixtureId`, `fixturePath` (link to the match page).
- Market level: `bookmakerMarketId`, `marketActive`.
- Price level: `active`, `price`, `betslip` (often null), `bookmakerOutcomeId`, `bookmakerChangedAt`, `changedAt`, `limit`, `mainLine`.
- A price is usable only if `bookmakerIsActive` and not `suspended` and `marketActive` and `active`. An old `changedAt` alone does not mean stale.

## Other endpoints worth knowing
- **`GET /v4/historical-odds?fixtureId=..&bookmakers=a,b,c`** never uses quota (3 s between calls, max 3 bookmakers). On the free plan it only works for finished fixtures (`statusId=2`). History goes back to January 2026. Use it to backtest Pinnacle vs Betika before paying for a plan.
- **`GET /v4/settlements?fixtureId=..`** grades each outcome: `WIN`, `LOSE`, `HALFWIN`, `HALFLOSS`, `PUSH`, `CANCELLED`, `UNDECIDED`. Useful for grading the bets we placed (quarter lines included).
- `odds-by-tournaments` returns participant IDs, not team names. Names come from `GET /v4/participants?sportId=10` (one map of id to name, cache it) or `/v4/fixtures` (has `participant1Name` / `participant2Name`).
- `GET /v4/tournaments?sportId=10` gives `tournamentId`, name, country and counts of upcoming fixtures, to pick `TOURNAMENT_IDS`.
- `GET /v4/fixtures` needs `tournamentId`, or `sportId` with a `from`/`to` window (under 10 days apart).
- `POST /v4/account/refresh-api-key` rotates the key if it leaks.
- Polling advice from the docs: cache reference data once a day, poll rarely far from kick-off and more often near it, and only react when `changedAt` moves.
- v4 has no WebSocket; v5 (enterprise, separate keys) has streaming, real-time Pinnacle and no monthly quota.
