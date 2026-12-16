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
