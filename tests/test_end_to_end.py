"""Run discovery and the backtest against a fake OddsPapi API (no network, no quota)."""
import json

import httpx
import pytest

import scanner.backtest as bt
import scanner.discover_markets as dm
import scanner.oddspapi_client as oc

MARKETS = [
    {"marketId": 1068, "marketLength": 2, "marketName": "Asian Handicap -0.25", "playerProp": False, "sportId": 10,
     "handicap": -0.25, "period": "fulltime", "marketType": "spreads",
     "outcomes": [{"outcomeId": 1068, "outcomeName": "1"}, {"outcomeId": 1069, "outcomeName": "2"}]},
    {"marketId": 101, "marketLength": 3, "marketName": "Full Time Result", "playerProp": False, "sportId": 10,
     "handicap": 0, "period": "fulltime", "marketType": "1x2",
     "outcomes": [{"outcomeId": 101, "outcomeName": "1"}, {"outcomeId": 102, "outcomeName": "X"},
                  {"outcomeId": 103, "outcomeName": "2"}]},
]


def price(p, **extra):
    return {"players": {"0": {"active": True, "betslip": None, "bookmakerOutcomeId": "x", "price": p,
                              "changedAt": "2026-12-16T10:00:00Z", "bookmakerChangedAt": None, "limit": None, **extra}}}


def odds_fixture(slug):
    return {"fixtureId": "id1", "statusId": 0, "startTime": "2026-12-20T15:00:00Z", "tournamentId": 17,
            "bookmakerOdds": {slug: {"bookmakerIsActive": True, "suspended": False, "bookmakerFixtureId": "B1",
                                     "fixturePath": "https://www.betika.com/en-ke/m/1",
                                     "markets": {"1068": {"bookmakerMarketId": "AH-0.25", "marketActive": True,
                                                          "outcomes": {"1068": price(2.1), "1069": price(1.8)}}}}}}


def hist(p):
    return {"players": {"0": [{"createdAt": "2026-12-01T12:00:00+00:00", "price": p, "active": True}]}}


HISTORY = {"fixtureId": "id9", "bookmakers": {
    "pinnacle+30": {"markets": {"1068": {"outcomes": {"1068": hist(1.95), "1069": hist(1.95)}}}},
    "betika": {"markets": {"1068": {"outcomes": {"1068": hist(2.15), "1069": hist(1.75)}}}}}}


def handler(request: httpx.Request) -> httpx.Response:
    path, q = request.url.path, request.url.params
    assert q["apiKey"] == "test-key"
    if path.endswith("/account"):
        return httpx.Response(200, json={"api_key": "test-key", "current_subscription_id": "s1", "subscriptions": [
            {"subscription_id": "s1", "is_active": True, "request_limit": 250, "request_count": 10,
             "sport_ids": [10], "bookmakers": {"pinnacle+30": {}, "betika": {}}}]})
    if path.endswith("/markets"):
        return httpx.Response(200, json=MARKETS)
    if path.endswith("/bookmakers"):
        return httpx.Response(200, json=[{"bookmakerName": "Pinnacle", "slug": "pinnacle+30", "liveOdds": False, "cloneOf": None},
                                         {"bookmakerName": "Betika KE", "slug": "betika", "liveOdds": False, "cloneOf": None}])
    if path.endswith("/tournaments"):
        return httpx.Response(200, json=[{"tournamentId": 17, "tournamentName": "Premier League", "categoryName": "England",
                                          "upcomingFixtures": 4, "futureFixtures": 6}])
    if path.endswith("/participants"):
        return httpx.Response(200, json={"1": "Arsenal", "2": "Chelsea"})
    if path.endswith("/odds-by-tournaments"):
        return httpx.Response(200, json=[odds_fixture(q["bookmaker"])])
    if path.endswith("/fixtures"):
        assert q["statusId"] == "2"
        return httpx.Response(200, json=[{"fixtureId": "id9", "tournamentId": 17, "statusId": 2,
                                          "startTime": "2026-12-01T15:00:00Z", "trueStartTime": None,
                                          "participant1Name": "Arsenal", "participant2Name": "Chelsea"}])
    if path.endswith("/historical-odds"):
        assert q["bookmakers"] == "pinnacle+30,betika"
        return httpx.Response(200, json=HISTORY)
    return httpx.Response(404, json={"error": {"code": "NOT_FOUND"}})


@pytest.fixture
def fake_api(tmp_path, monkeypatch):
    monkeypatch.setenv("ODDSPAPI_API_KEY", "test-key")
    monkeypatch.setenv("TOURNAMENT_IDS", "17")
    monkeypatch.setenv("WHT_ENABLED", "true")
    monkeypatch.setenv("EXCISE_RATE", "0")
    monkeypatch.setenv("MIN_EV_PERCENT", "3")
    for mod in (dm, bt):
        monkeypatch.setattr(mod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(bt, "HISTORY_DIR", tmp_path / "history")
    real_init = oc.OddsPapiClient.__init__

    def init(self, api_key, **kw):
        kw.setdefault("transport", httpx.MockTransport(handler))
        kw.setdefault("sleep", lambda s: None)
        real_init(self, api_key, **kw)

    monkeypatch.setattr(oc.OddsPapiClient, "__init__", init)
    return tmp_path


def test_discovery_then_backtest(fake_api, capsys):
    assert dm.main([]) == 0
    out = capsys.readouterr().out
    assert "betika: found" in out and "soccer AH: 1" in out
    summary = json.loads((fake_api / "discovery_summary.json").read_text())
    assert summary["commonAhMarketIds"] == [1068]
    assert summary["samples"]["betika"]["example"]["fixturePath"].startswith("https://www.betika.com")
    assert "api_key" not in (fake_api / "account.json").read_text()

    assert bt.main(["--excise", "0,0.125"]) == 0
    report = json.loads((fake_api / "backtest_report.json").read_text())
    sc = report["scenarios"]
    assert sc["no tax"]["opportunities"] == 1          # 2.15 vs fair 1.95 = +10%
    assert sc["WHT 20%"]["opportunities"] == 0          # after tax: 1.92 vs 1.95
    assert (fake_api / "history").exists()
