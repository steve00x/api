"""Market discovery: find the Asian Handicap market IDs and check the plan.

Run from the repository root:
    python -m scanner.discover_markets                 # uses TOURNAMENT_IDS[0] for the sample
    python -m scanner.discover_markets --sample-tournament 17
    python -m scanner.discover_markets --no-sample

Costs about 6 requests of the monthly quota (/account is free):
  /markets, /bookmakers, /tournaments, /participants, and with the sample
  /odds-by-tournaments once for the soft and once for the sharp bookmaker.

Writes to scanner/data/:
  account.json, ah_markets.json, bookmakers.json, tournaments_soccer.json,
  participants_soccer.json, sample_<bookmaker>.json, discovery_summary.json
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from collections import Counter
from pathlib import Path

from .config import DATA_DIR, Settings
from .markets import SOCCER, format_line, line_variants, parse_ah_markets, save_ah_markets
from .oddspapi_client import OddsPapiClient, OddsPapiError

log = logging.getLogger("discover")

REQUESTS_NEEDED = 6


def save(name: str, data) -> Path:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    path = DATA_DIR / name
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False))
    return path


def check_account(client: OddsPapiClient, s: Settings) -> dict:
    account = client.account()
    # Never write the key to disk.
    redacted = {k: v for k, v in account.items() if k != "api_key"}
    save("account.json", redacted)

    subs = account.get("subscriptions") or []
    current = next(
        (x for x in subs if x.get("subscription_id") == account.get("current_subscription_id")),
        next((x for x in subs if x.get("is_active")), subs[0] if subs else {}),
    )
    books = current.get("bookmakers") or {}
    limit, used = current.get("request_limit"), current.get("request_count")
    remaining = (limit - used) if isinstance(limit, int) and isinstance(used, int) else None

    print("\n== Plan (GET /v4/account, free)")
    print(f"  active: {current.get('is_active')}  valid until: {current.get('valid_until')}")
    print(f"  requests used: {used} of {limit}  -> remaining: {remaining}")
    print(f"  sports: {current.get('sport_ids')}")
    for slug in (s.sharp_bookmaker, s.soft_bookmaker):
        # An empty bookmaker map is how a plan with "all bookmakers" may look, so only warn.
        status = "included" if slug in books else ("not listed" if books else "plan lists no bookmakers")
        print(f"  {slug}: {status}")
    if current.get("sport_ids") and SOCCER not in current["sport_ids"]:
        print("  WARNING: soccer (sportId 10) is not in this plan")
    return {"remaining": remaining, "bookmakers": list(books), "sport_ids": current.get("sport_ids")}


def discover_markets(client: OddsPapiClient) -> list:
    catalogue = client.markets(language="en")
    ah = parse_ah_markets(catalogue)
    path = DATA_DIR / "ah_markets.json"
    save_ah_markets(ah, path)
    by_period = Counter(m.period for m in ah)
    print("\n== Asian Handicap markets (GET /v4/markets)")
    print(f"  catalogue size: {len(catalogue)} markets; soccer AH: {len(ah)} {dict(by_period)}")
    for period in ("fulltime", "p1"):
        lines = [m for m in ah if m.period == period]
        if not lines:
            print(f"  {period}: none found")
            continue
        show = ", ".join(f"{format_line(m.handicap)}={m.marketId}" for m in lines if abs(m.handicap) <= 1.5)
        print(f"  {period} (home line=marketId, |line|<=1.5): {show}")
    print(f"  saved {path}")
    return ah


def check_bookmakers(client: OddsPapiClient, s: Settings) -> dict:
    books = client.bookmakers()
    save("bookmakers.json", books)
    found = {}
    print("\n== Bookmakers (GET /v4/bookmakers)")
    for slug in (s.sharp_bookmaker, s.soft_bookmaker):
        entry = next((b for b in books if b.get("slug") == slug), None)
        found[slug] = entry
        if entry:
            clone = f", clone of {entry['cloneOf']}" if entry.get("cloneOf") else ""
            print(f"  {slug}: found ({entry.get('bookmakerName')}, live odds {entry.get('liveOdds')}{clone})")
        else:
            similar = [b["slug"] for b in books if slug.split("+")[0][:4] in b.get("slug", "")]
            print(f"  {slug}: NOT FOUND. Similar slugs: {similar[:10]}")
    return found


def list_tournaments(client: OddsPapiClient) -> list[dict]:
    tournaments = client.tournaments(SOCCER, language="en")
    save("tournaments_soccer.json", tournaments)
    busiest = sorted(
        tournaments,
        key=lambda t: (t.get("upcomingFixtures") or 0) + (t.get("futureFixtures") or 0),
        reverse=True,
    )
    print("\n== Soccer tournaments (GET /v4/tournaments)")
    print(f"  {len(tournaments)} tournaments. Busiest:")
    for t in busiest[:15]:
        print(
            f"  {t['tournamentId']:>7}  {t.get('categoryName', '')} - {t.get('tournamentName', '')}"
            f"  (next 24h: {t.get('upcomingFixtures')}, later: {t.get('futureFixtures')})"
        )
    return busiest


def fetch_participants(client: OddsPapiClient) -> None:
    participants = client.get("/participants", sportId=SOCCER, language="en")
    path = save("participants_soccer.json", participants)
    print(f"\n== Participants (GET /v4/participants): {len(participants)} soccer teams, saved {path}")


def sample_odds(client: OddsPapiClient, tournament_id: int, slug: str, ah_ids: dict[int, object]) -> dict:
    fixtures = client.odds_by_tournaments([tournament_id], slug)
    safe = slug.replace("+", "_plus_")
    save(f"sample_{safe}.json", fixtures)
    if isinstance(fixtures, dict):
        fixtures = [fixtures]

    market_counts: Counter = Counter()
    ah_fixtures = 0
    example = None
    for fx in fixtures:
        book = (fx.get("bookmakerOdds") or {}).get(slug)
        if not book:
            continue
        ah_here = [mid for mid in book.get("markets", {}) if int(mid) in ah_ids]
        if ah_here:
            ah_fixtures += 1
        for mid in ah_here:
            market_counts[int(mid)] += 1
            if example is None:
                market = book["markets"][mid]
                outcome_id, outcome = next(iter(market["outcomes"].items()))
                price = outcome["players"].get("0") or next(iter(outcome["players"].values()))
                example = {
                    "fixtureId": fx.get("fixtureId"),
                    "startTime": fx.get("startTime"),
                    "statusId": fx.get("statusId"),
                    "bookmakerFixtureId": book.get("bookmakerFixtureId"),
                    "fixturePath": book.get("fixturePath"),
                    "marketId": int(mid),
                    "bookmakerMarketId": market.get("bookmakerMarketId"),
                    "marketActive": market.get("marketActive"),
                    "outcomeId": int(outcome_id),
                    "bookmakerOutcomeId": price.get("bookmakerOutcomeId"),
                    "betslip": price.get("betslip"),
                    "price": price.get("price"),
                    "active": price.get("active"),
                    "limit": price.get("limit"),
                    "changedAt": price.get("changedAt"),
                    "bookmakerChangedAt": price.get("bookmakerChangedAt"),
                }

    print(f"\n== Sample odds: {slug}, tournament {tournament_id} (GET /v4/odds-by-tournaments)")
    print(f"  fixtures returned: {len(fixtures)}; with Asian Handicap: {ah_fixtures}")
    if market_counts:
        lines = sorted(market_counts, key=lambda mid: (ah_ids[mid].period, ah_ids[mid].handicap))
        print(
            "  AH lines priced: "
            + ", ".join(f"{ah_ids[m].period}:{format_line(ah_ids[m].handicap)}" for m in lines)
        )
    if example:
        print("  example price:")
        for k, v in example.items():
            print(f"    {k}: {v}")
    else:
        print("  no Asian Handicap prices in this tournament for this bookmaker")
    return {
        "fixtures": len(fixtures),
        "fixturesWithAH": ah_fixtures,
        "ahMarketIds": sorted(market_counts),
        "example": example,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sample-tournament", type=int, help="tournamentId for the odds sample")
    parser.add_argument("--no-sample", action="store_true", help="skip the two odds sample requests")
    parser.add_argument("--no-participants", action="store_true", help="skip the team-name download")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)s %(message)s")

    s = Settings()
    s.require_key()
    summary: dict = {}
    with OddsPapiClient(s.api_key) as client:
        try:
            plan = check_account(client, s)
            summary["plan"] = plan
            needed = REQUESTS_NEEDED - (2 if args.no_sample else 0) - (1 if args.no_participants else 0)
            if plan["remaining"] is not None and plan["remaining"] < needed:
                print(f"\nOnly {plan['remaining']} requests left; discovery needs {needed}. Stopping.")
                return 2

            ah = discover_markets(client)
            ah_ids = {m.marketId: m for m in ah}
            summary["ahMarkets"] = len(ah)
            summary["bookmakers"] = {k: bool(v) for k, v in check_bookmakers(client, s).items()}
            busiest = list_tournaments(client)
            if not args.no_participants:
                fetch_participants(client)

            if not args.no_sample and ah_ids:
                tid = args.sample_tournament or (s.tournament_ids[0] if s.tournament_ids else None)
                if tid is None and busiest:
                    tid = busiest[0]["tournamentId"]
                    print(f"\nNo TOURNAMENT_IDS set; sampling the busiest tournament, {tid}.")
                summary["sampleTournament"] = tid
                summary["samples"] = {}
                for slug in (s.soft_bookmaker, s.sharp_bookmaker):
                    summary["samples"][slug] = sample_odds(client, tid, slug, ah_ids)

                soft = summary["samples"][s.soft_bookmaker]
                sharp = summary["samples"][s.sharp_bookmaker]
                common = sorted(set(soft["ahMarketIds"]) & set(sharp["ahMarketIds"]))
                summary["commonAhMarketIds"] = common
                print("\n== Comparison")
                print(f"  AH lines priced by both {s.soft_bookmaker} and {s.sharp_bookmaker}: {len(common)}")
                ex = soft.get("example")
                if ex:
                    m = ah_ids[ex["marketId"]]
                    side = "home" if ex["outcomeId"] == m.homeOutcomeId else "away"
                    line = m.side_line(side)
                    print(f"  executor line text to look for ({side} {format_line(line)}): {line_variants(line)}")
        except OddsPapiError as exc:
            print(f"\nOddsPapi error: {exc}")
            save("discovery_summary.json", summary)
            return 1

    path = save("discovery_summary.json", summary)
    print(f"\nDone. Summary saved to {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
