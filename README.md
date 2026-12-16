# Asian Handicap +EV bot (OddsPapi + Betika)

Compares Betika's Asian Handicap prices with Pinnacle's (devigged) to find bets
with positive expected value after Kenyan tax, and later places them through a
browser on Betika.

**Status:** OddsPapi client, market discovery and the historical backtest are
done. The live scanner and the browser executor come next, once the backtest
shows there is an edge worth chasing.

## Setup

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # then put your OddsPapi key in ODDSPAPI_API_KEY
```

## 1. Discovery (about 6 requests of your quota)

```bash
python -m scanner.discover_markets
```

Checks your plan (free call), then saves to `scanner/data/`:

- `ah_markets.json`: every soccer Asian Handicap `marketId` (Full Time and 1st
  Half), its line and the home/away `outcomeId`s.
- `bookmakers.json`, `tournaments_soccer.json`, `participants_soccer.json`.
- `sample_betika.json` and `sample_pinnacle_plus_30.json`: real odds for one
  league, showing which AH lines Betika prices and its `bookmakerOutcomeId`,
  `betslip` and `fixturePath` values.

Pick your leagues from the printed tournament list and put their IDs in
`TOURNAMENT_IDS`.

## 2. Backtest (1 request per league; history is free)

```bash
python -m scanner.backtest --days 14 --excise 0,0.125,0.15
```

Replays every price change of Pinnacle and Betika before kick-off on finished
matches and reports, for each tax scenario: how many +EV moments there were,
how big, how long they lasted, and whether they beat Pinnacle's closing line.
Results: `scanner/data/backtest_report.json` and `backtest_opportunities.csv`.
Downloaded history is cached, so re-running with other settings is free.

## Tests

```bash
python -m pytest -q
```

## Notes

- See `docs/oddspapi-v4-notes.md` for the API facts this is built on
  (quota, rate limits, market IDs, `pinnacle+30`).
- Tax maths is in `scanner/evmath.py`. Check the excise rate and how Betika's
  betslip deducts it before trusting the numbers.
