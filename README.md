# Asian Handicap +EV bot (OddsPapi + Betika)

Compares Betika's Asian Handicap prices with Pinnacle's (devigged) to find bets
with positive expected value after Kenyan tax, and later places them through a
browser on Betika. Written in JavaScript (Node.js 18.17 or newer).

**Status:** OddsPapi client, market discovery and the historical backtest are
done. The live scanner and the browser executor come next, once the backtest
shows there is an edge worth chasing.

## Setup (VS Code)

1. Install [Node.js](https://nodejs.org) LTS (20 or 22).
2. Open this folder in VS Code, then open a terminal (**Terminal → New Terminal**).
3. Install and configure:

   ```bash
   npm install
   cp .env.example .env
   ```

   On Windows PowerShell use `copy .env.example .env`.
4. Open `.env` and put your OddsPapi key after `ODDSPAPI_API_KEY=`.

You can run everything below from the terminal, or from VS Code's **Run and
Debug** panel (Ctrl+Shift+D), which has "Discover markets", "Backtest" and
"Tests" entries.

## 1. Discovery (about 6 requests of your quota)

```bash
npm run discover
```

Checks your plan (free call) and stops if too few requests are left. Then saves
to `scanner/data/`:

- `ah_markets.json`: every soccer Asian Handicap `marketId` (Full Time and 1st
  Half), its line and the home/away `outcomeId`s.
- `bookmakers.json`, `tournaments_soccer.json`, `participants_soccer.json`.
- `sample_betika.json` and `sample_pinnacle_plus_30.json`: real odds for one
  league, showing which AH lines Betika prices and its `bookmakerOutcomeId`,
  `betslip` and `fixturePath` values.

Options: `npm run discover -- --sample-tournament 17`, `--no-sample`,
`--no-participants`.

Pick your leagues from the printed tournament list and put their IDs in
`TOURNAMENT_IDS`.

## 2. Backtest (1 request per league; history is free)

```bash
npm run backtest -- --days 14 --excise 0,0.125,0.15
```

Replays every Pinnacle and Betika price change before kick-off on finished
matches and reports, for each tax scenario: how many +EV moments there were,
how big, how long they lasted, and whether they beat Pinnacle's closing line.
Results go to `scanner/data/backtest_report.json` and
`backtest_opportunities.csv` (opens in Excel). Downloaded history is cached, so
re-running with other settings is free.

Options: `--tournaments 17,8`, `--max-fixtures 80`, `--min-ev 2`,
`--sharp-settle 60` (ignore moments within 60 s of a Pinnacle price move).

## Tests

```bash
npm test
```

## Notes

- `docs/oddspapi-v4-notes.md` has the API facts this is built on (quota, rate
  limits, market IDs, `pinnacle+30`).
- Tax maths is in `scanner/evmath.js`. Check the excise rate and how Betika's
  betslip deducts it before trusting the numbers.
