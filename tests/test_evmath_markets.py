import math

from scanner.evmath import TaxModel, devig_two_way, expected_value, min_acceptable_odds
from scanner.markets import format_line, line_variants, parse_ah_markets, split_line


def test_devig_sums_to_one_and_removes_margin():
    p1, p2 = devig_two_way(1.95, 1.95)
    assert math.isclose(p1, 0.5) and math.isclose(p1 + p2, 1.0)
    p1, p2 = devig_two_way(1.80, 2.10)
    assert math.isclose(p1 + p2, 1.0)
    assert p1 > p2


def test_tax_effective_odds():
    wht = TaxModel(wht_rate=0.20)
    assert math.isclose(wht.effective_odds(2.0), 1.8)
    both = TaxModel(wht_rate=0.20, excise_rate=0.125)
    assert math.isclose(both.effective_odds(2.0), 1.8 / 1.125)


def test_ev_and_min_odds_round_trip():
    tax = TaxModel(wht_rate=0.20)
    p = 0.5
    assert math.isclose(expected_value(2.10, p), 0.05)
    o = min_acceptable_odds(p, 0.01, tax)
    assert expected_value(o, p, tax) >= 0.01 - 1e-12
    assert expected_value(o - 0.01, p, tax) < 0.01
    # with tax, a fair 2.0 needs much higher soft odds
    assert o > 2.2


def test_parse_ah_markets_filters_spreads():
    catalogue = [
        {"marketId": 101, "sportId": 10, "marketType": "1x2", "period": "fulltime", "handicap": 0,
         "playerProp": False, "outcomes": [{"outcomeId": 101, "outcomeName": "1"}, {"outcomeId": 102, "outcomeName": "X"},
                                            {"outcomeId": 103, "outcomeName": "2"}]},
        {"marketId": 1068, "sportId": 10, "marketType": "spreads", "period": "fulltime", "handicap": -0.25,
         "playerProp": False, "outcomes": [{"outcomeId": 1068, "outcomeName": "1"}, {"outcomeId": 1069, "outcomeName": "2"}]},
        {"marketId": 2000, "sportId": 10, "marketType": "spreads", "period": "p1", "handicap": 0.5,
         "playerProp": False, "outcomes": [{"outcomeId": 2001, "outcomeName": "2"}, {"outcomeId": 2000, "outcomeName": "1"}]},
        {"marketId": 3000, "sportId": 11, "marketType": "spreads", "period": "fulltime", "handicap": 1.5,
         "playerProp": False, "outcomes": [{"outcomeId": 3000, "outcomeName": "1"}, {"outcomeId": 3001, "outcomeName": "2"}]},
    ]
    ah = parse_ah_markets(catalogue)
    assert [m.marketId for m in ah] == [1068, 2000]
    assert ah[1].homeOutcomeId == 2000 and ah[1].awayOutcomeId == 2001
    assert ah[0].side_line("away") == 0.25


def test_lines():
    assert format_line(-0.25) == "-0.25"
    assert format_line(0.5) == "+0.5"
    assert format_line(1.0) == "+1"
    assert format_line(0) == "0"
    assert split_line(-0.25) == (0.0, -0.5)
    assert split_line(0.75) == (0.5, 1.0)
    assert split_line(-0.5) is None
    variants = line_variants(-0.25)
    assert "0, -0.5" in variants and "-0.25" in variants
