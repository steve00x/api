from scanner.backtest import replay_market
from scanner.evmath import TaxModel
from scanner.markets import AHMarket

M = AHMarket(marketId=1068, period="fulltime", handicap=-0.25, homeOutcomeId=1068, awayOutcomeId=1069, marketName="AH")
FX = {"fixtureId": "f1", "startTime": "2026-11-01T15:00:00Z", "trueStartTime": None, "tournamentId": 17,
      "participant1Name": "Home", "participant2Name": "Away"}


def entry(ts, price, active=True):
    return {"createdAt": ts, "price": price, "active": active}


def history(soft_home):
    sharp = {"1068": {"players": {"0": [entry("2026-11-01T12:00:00Z", 1.95), entry("2026-11-01T14:00:00Z", 1.90)]}},
             "1069": {"players": {"0": [entry("2026-11-01T12:00:00Z", 1.95), entry("2026-11-01T14:00:00Z", 2.00)]}}}
    soft = {"1068": {"players": {"0": soft_home}},
            "1069": {"players": {"0": [entry("2026-11-01T12:00:00Z", 1.80)]}}}
    return {"bookmakers": {"pinnacle+30": {"markets": {"1068": {"outcomes": sharp}}},
                           "betika": {"markets": {"1068": {"outcomes": soft}}}}}


def test_replay_finds_window_and_clv():
    # Betika home 2.10 from 12:00, cut to 1.85 at 13:00. Pinnacle fair home = 2.00 then shortens.
    h = history([entry("2026-11-01T12:00:00Z", 2.10), entry("2026-11-01T13:00:00Z", 1.85)])
    opps = replay_market(h, FX, M, "pinnacle+30", "betika", TaxModel(), "no tax", 0.03, 0)
    assert len(opps) == 1
    o = opps[0]
    assert o.side == "home" and o.line == "-0.25"
    assert o.durationSec == 3600
    assert o.bestEvPct == 5.0
    # closing fair home odds = 1/(0.5128..) ~ 1.95 -> CLV ~ +7.7%
    assert o.closingFairOdds < 2.0 and o.clvPct > 5


def test_tax_removes_edge():
    h = history([entry("2026-11-01T12:00:00Z", 2.10)])
    opps = replay_market(h, FX, M, "pinnacle+30", "betika", TaxModel(wht_rate=0.2), "wht", 0.03, 0)
    assert opps == []


def test_prices_after_kickoff_ignored():
    h = history([entry("2026-11-01T15:30:00Z", 3.00)])
    assert replay_market(h, FX, M, "pinnacle+30", "betika", TaxModel(), "x", 0.03, 0) == []
