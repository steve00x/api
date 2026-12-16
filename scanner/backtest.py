"""Backtest: replay free historical odds to see if Betika had +EV Asian Handicap prices.

Run from the repository root (after discover_markets):
    python -m scanner.backtest                            # TOURNAMENT_IDS, last 14 days
    python -m scanner.backtest --tournaments 17,8 --days 21 --max-fixtures 80
    python -m scanner.backtest --excise 0,0.125,0.15      # compare excise rates

Quota: 1 request per tournament (GET /v4/fixtures to list finished matches).
GET /v4/historical-odds is free (one call every 3 s) and responses are cached in
scanner/data/history/, so re-running with other settings costs nothing.

How it works: for every finished fixture it rebuilds both bookmakers' price
timelines for each Asian Handicap line, and steps through every price change
before kick-off. At each moment it devigs Pinnacle's two prices, applies the tax
to Betika's price and records the periods where EV >= --min-ev. Each period
("opportunity") gets its best EV, how long it lasted, and the closing-line
value: EV measured against Pinnacle's last price before kick-off.
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import statistics
import sys
from bisect import bisect_right
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .config import DATA_DIR, Settings
from .evmath import TaxModel, devig_two_way, expected_value
from .markets import AHMarket, format_line, load_ah_markets, parse_ah_markets, save_ah_markets
from .oddspapi_client import OddsPapiClient, OddsPapiError

log = logging.getLogger("backtest")
HISTORY_DIR = DATA_DIR / "history"


def parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


# --------------------------------------------------------------------------
# Timelines
# --------------------------------------------------------------------------
class Series:
    """Price history of one outcome at one bookmaker, oldest first."""

    def __init__(self, entries: list[dict]):
        rows = []
        for e in entries:
            if e.get("price") is None or not e.get("createdAt"):
                continue
            rows.append((parse_ts(e["createdAt"]), float(e["price"]), bool(e.get("active", True))))
        rows.sort(key=lambda r: r[0])
        self.times = [r[0] for r in rows]
        self.rows = rows

    def at(self, t: datetime) -> tuple[datetime, float, bool] | None:
        i = bisect_right(self.times, t)
        return self.rows[i - 1] if i else None

    def __bool__(self) -> bool:
        return bool(self.rows)


def outcome_series(history: dict, slug: str, market_id: int, outcome_id: int) -> Series:
    book = (history.get("bookmakers") or {}).get(slug) or {}
    market = (book.get("markets") or {}).get(str(market_id)) or {}
    outcome = (market.get("outcomes") or {}).get(str(outcome_id)) or {}
    players = outcome.get("players") or {}
    return Series(players.get("0") or [])


# --------------------------------------------------------------------------
# Replay
# --------------------------------------------------------------------------
@dataclass
class Opportunity:
    scenario: str
    fixtureId: str
    match: str
    tournamentId: int
    marketId: int
    period: str
    side: str
    line: str
    openedAt: str
    minutesBeforeKickoff: float
    durationSec: float
    softOdds: float
    fairOdds: float
    bestEvPct: float
    closingFairOdds: float | None
    clvPct: float | None


def replay_market(
    history: dict,
    fx: dict,
    m: AHMarket,
    sharp: str,
    soft: str,
    tax: TaxModel,
    scenario: str,
    min_ev: float,
    sharp_settle_sec: float,
) -> list[Opportunity]:
    s_home = outcome_series(history, sharp, m.marketId, m.homeOutcomeId)
    s_away = outcome_series(history, sharp, m.marketId, m.awayOutcomeId)
    b_home = outcome_series(history, soft, m.marketId, m.homeOutcomeId)
    b_away = outcome_series(history, soft, m.marketId, m.awayOutcomeId)
    if not (s_home and s_away and (b_home or b_away)):
        return []

    kickoff = parse_ts(fx.get("trueStartTime") or fx["startTime"])
    times = sorted({t for s in (s_home, s_away, b_home, b_away) for t in s.times if t < kickoff})
    if not times:
        return []

    def fair_at(t):
        h, a = s_home.at(t), s_away.at(t)
        if not h or not a or not (h[2] and a[2]):
            return None
        p_home, p_away = devig_two_way(h[1], a[1])
        last_change = max(h[0], a[0])
        return p_home, p_away, last_change

    closing = fair_at(kickoff - timedelta(microseconds=1))
    match = f"{fx.get('participant1Name', fx.get('participant1Id'))} v {fx.get('participant2Name', fx.get('participant2Id'))}"

    found: list[Opportunity] = []
    for side, series in (("home", b_home), ("away", b_away)):
        if not series:
            continue
        open_opp: dict | None = None
        for t in times + [kickoff]:
            ev = None
            if t < kickoff:
                fair = fair_at(t)
                price = series.at(t)
                if fair and price and price[2]:
                    p = fair[0] if side == "home" else fair[1]
                    # A sharp price that just moved may not be settled yet; skip it.
                    if (t - fair[2]).total_seconds() >= sharp_settle_sec:
                        ev = expected_value(price[1], p, tax)
                        cur = (price[1], p)
            if ev is not None and ev >= min_ev:
                if open_opp is None:
                    open_opp = {"start": t, "best": ev, "odds": cur[0], "p": cur[1]}
                elif ev > open_opp["best"]:
                    open_opp.update(best=ev, odds=cur[0], p=cur[1])
            elif open_opp is not None:
                clv = None
                close_odds = None
                if closing:
                    p_close = closing[0] if side == "home" else closing[1]
                    close_odds = round(1 / p_close, 3)
                    clv = round(expected_value(open_opp["odds"], p_close, tax) * 100, 2)
                found.append(
                    Opportunity(
                        scenario=scenario,
                        fixtureId=fx["fixtureId"],
                        match=match,
                        tournamentId=fx.get("tournamentId"),
                        marketId=m.marketId,
                        period=m.period,
                        side=side,
                        line=format_line(m.side_line(side)),
                        openedAt=open_opp["start"].isoformat(),
                        minutesBeforeKickoff=round((kickoff - open_opp["start"]).total_seconds() / 60, 1),
                        durationSec=round((t - open_opp["start"]).total_seconds(), 1),
                        softOdds=open_opp["odds"],
                        fairOdds=round(1 / open_opp["p"], 3),
                        bestEvPct=round(open_opp["best"] * 100, 2),
                        closingFairOdds=close_odds,
                        clvPct=clv,
                    )
                )
                open_opp = None
    return found


def soft_coverage(history: dict, slug: str, ah: dict[int, AHMarket]) -> list[int]:
    book = (history.get("bookmakers") or {}).get(slug) or {}
    return [int(mid) for mid in (book.get("markets") or {}) if int(mid) in ah]


# --------------------------------------------------------------------------
# Data loading
# --------------------------------------------------------------------------
def load_ah(client: OddsPapiClient | None) -> dict[int, AHMarket]:
    path = DATA_DIR / "ah_markets.json"
    if not path.exists():
        if client is None:
            raise SystemExit("scanner/data/ah_markets.json missing: run python -m scanner.discover_markets first")
        print("ah_markets.json missing, fetching /v4/markets (1 request)")
        save_ah_markets(parse_ah_markets(client.markets(language="en")), path)
    return load_ah_markets(path)


def finished_fixtures(client: OddsPapiClient, tournament_id: int, days: int) -> list[dict]:
    cache = DATA_DIR / "fixtures" / f"{tournament_id}_{days}d_{datetime.now(timezone.utc):%Y%m%d}.json"
    if cache.exists():
        return json.loads(cache.read_text())
    now = datetime.now(timezone.utc)
    fixtures = client.fixtures(
        tournamentId=tournament_id,
        statusId=2,
        **{"from": (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ"), "to": now.strftime("%Y-%m-%dT%H:%M:%SZ")},
    )
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(fixtures))
    return fixtures


def load_history(client: OddsPapiClient, fixture_id: str, books: str) -> dict:
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    path = HISTORY_DIR / f"{fixture_id}__{books.replace('+', '_plus_').replace(',', '_')}.json"
    if path.exists():
        return json.loads(path.read_text())
    data = client.get("/historical-odds", fixtureId=fixture_id, bookmakers=books)
    path.write_text(json.dumps(data))
    return data


# --------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------
def summarise(opps: list[Opportunity], fixtures_used: int) -> dict:
    if not opps:
        return {"opportunities": 0, "fixturesWithOpp": 0, "fixturesReplayed": fixtures_used}
    evs = [o.bestEvPct for o in opps]
    durs = [o.durationSec for o in opps]
    clvs = [o.clvPct for o in opps if o.clvPct is not None]
    return {
        "opportunities": len(opps),
        "fixturesReplayed": fixtures_used,
        "fixturesWithOpp": len({o.fixtureId for o in opps}),
        "perFixture": round(len(opps) / max(fixtures_used, 1), 2),
        "avgBestEvPct": round(statistics.mean(evs), 2),
        "medianDurationSec": round(statistics.median(durs), 1),
        "lasting60sPlus": sum(d >= 60 for d in durs),
        "lasting5minPlus": sum(d >= 300 for d in durs),
        "avgClvPct": round(statistics.mean(clvs), 2) if clvs else None,
        "positiveClvShare": round(sum(c > 0 for c in clvs) / len(clvs), 2) if clvs else None,
        "fulltime": sum(o.period == "fulltime" for o in opps),
        "firstHalf": sum(o.period == "p1" for o in opps),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tournaments", help="comma-separated tournamentIds (default TOURNAMENT_IDS)")
    parser.add_argument("--days", type=int, default=14, help="look back this many days (default 14)")
    parser.add_argument("--max-fixtures", type=int, default=60, help="cap on fixtures to replay (default 60)")
    parser.add_argument("--min-ev", type=float, help="EV threshold in percent (default MIN_EV_PERCENT)")
    parser.add_argument("--excise", help="comma-separated excise rates to compare, e.g. 0,0.125,0.15")
    parser.add_argument("--sharp-settle", type=float, default=0.0,
                        help="ignore moments within N seconds of a Pinnacle price change (default 0)")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)s %(message)s")

    s = Settings()
    s.require_key()
    tournaments = [int(x) for x in args.tournaments.split(",")] if args.tournaments else s.tournament_ids
    if not tournaments:
        raise SystemExit("No tournaments: set TOURNAMENT_IDS in .env or pass --tournaments")
    min_ev = (args.min_ev if args.min_ev is not None else s.min_ev_percent) / 100

    wht = s.wht_rate if s.wht_enabled else 0.0
    excise_rates = [float(x) for x in args.excise.split(",")] if args.excise else sorted({0.0, s.excise_rate})
    scenarios = {"no tax": TaxModel()}
    if wht:
        scenarios[f"WHT {wht:.0%}"] = TaxModel(wht_rate=wht)
    for e in excise_rates:
        if e:
            scenarios[f"WHT {wht:.0%} + excise {e:.1%}"] = TaxModel(wht_rate=wht, excise_rate=e)

    books = f"{s.sharp_bookmaker},{s.soft_bookmaker}"
    all_opps: list[Opportunity] = []
    replayed = 0
    soft_lines: list[int] = []
    no_soft = 0
    with OddsPapiClient(s.api_key) as client:
        ah = load_ah(client)
        fixtures: list[dict] = []
        for tid in tournaments:
            try:
                got = finished_fixtures(client, tid, args.days)
            except OddsPapiError as exc:
                print(f"tournament {tid}: {exc}")
                continue
            print(f"tournament {tid}: {len(got)} finished fixtures in the last {args.days} days")
            fixtures.extend(got)
        fixtures.sort(key=lambda f: f.get("startTime", ""), reverse=True)
        fixtures = fixtures[: args.max_fixtures]
        print(f"replaying {len(fixtures)} fixtures (historical odds are free, about 3 s each when not cached)")

        for i, fx in enumerate(fixtures, 1):
            try:
                history = load_history(client, fx["fixtureId"], books)
            except OddsPapiError as exc:
                print(f"  {fx['fixtureId']}: {exc}")
                continue
            covered = soft_coverage(history, s.soft_bookmaker, ah)
            if not covered:
                no_soft += 1
                continue
            replayed += 1
            soft_lines.append(len(covered))
            for mid in covered:
                for name, tax in scenarios.items():
                    all_opps.extend(
                        replay_market(history, fx, ah[mid], s.sharp_bookmaker, s.soft_bookmaker,
                                      tax, name, min_ev, args.sharp_settle)
                    )
            if i % 10 == 0:
                print(f"  {i}/{len(fixtures)} done")

    print(f"\n== Coverage")
    print(f"  fixtures with {s.soft_bookmaker} AH prices: {replayed}; without: {no_soft}")
    if soft_lines:
        print(f"  AH lines per fixture at {s.soft_bookmaker}: avg {statistics.mean(soft_lines):.1f}")

    print(f"\n== Opportunities with EV >= {min_ev:.1%} before kick-off")
    report = {"settings": {"tournaments": tournaments, "days": args.days, "minEvPct": min_ev * 100,
                           "sharp": s.sharp_bookmaker, "soft": s.soft_bookmaker,
                           "sharpSettleSec": args.sharp_settle},
              "coverage": {"fixturesWithSoftAH": replayed, "fixturesWithoutSoftAH": no_soft},
              "scenarios": {}}
    for name in scenarios:
        summ = summarise([o for o in all_opps if o.scenario == name], replayed)
        report["scenarios"][name] = summ
        print(f"  [{name}]")
        for k, v in summ.items():
            print(f"     {k}: {v}")

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "backtest_report.json").write_text(json.dumps(report, indent=2))
    csv_path = DATA_DIR / "backtest_opportunities.csv"
    with csv_path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(Opportunity.__dataclass_fields__))
        w.writeheader()
        for o in all_opps:
            w.writerow(asdict(o))
    print(f"\nSaved {DATA_DIR / 'backtest_report.json'} and {csv_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
