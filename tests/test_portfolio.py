"""Holdings, value conversion, value sort and list width (D-032 ... D-036)."""
import pytest

from asset_vwr import analytics as an
from asset_vwr import portfolio as pf
from asset_vwr.config import ConfigError, parse_config
from asset_vwr.models import Asset


def _a(symbol, type="stock", holdings=None, provider_symbol="", currency=""):
    return Asset(symbol=symbol, provider="p", type=type, holdings=holdings,
                 provider_symbol=provider_symbol, currency=currency)


def test_fx_pair():
    assert pf.fx_pair(_a("EURCHF", "fx")) == ("EUR", "CHF")
    assert pf.fx_pair(_a("CHF", "fx", provider_symbol="EURCHF=X")) == ("EUR", "CHF")
    assert pf.fx_pair(_a("eur/usd", "fx")) == ("EUR", "USD")
    assert pf.fx_pair(_a("GOLD", "fx")) is None


def test_normalize_currency():
    assert pf.normalize_currency("GBp") == ("GBP", 0.01)
    assert pf.normalize_currency("GBX") == ("GBP", 0.01)
    assert pf.normalize_currency("usd") == ("USD", 1.0)


def test_build_rates_first_wins_and_skips_missing_price():
    assets = [_a("EURUSD", "fx"), _a("X", "fx", provider_symbol="EURUSD=X"),
              _a("EURCHF", "fx"), _a("AAPL")]
    rates = pf.build_rates(assets, {0: 1.10, 1: 9.9, 2: None, 3: 200.0})
    assert rates == {("EUR", "USD"): 1.10}


def test_convert_direct_inverse_minor_and_missing():
    rates = {("EUR", "USD"): 1.25, ("CHF", "EUR"): 1.05, ("EUR", "GBP"): 0.8}
    assert pf.convert(100, "EUR", "EUR", rates) == 100
    assert pf.convert(125, "USD", "EUR", rates) == pytest.approx(100)       # direct EURUSD
    assert pf.convert(100, "CHF", "EUR", rates) == pytest.approx(105)       # inverse CHFEUR
    assert pf.convert(8000, "GBp", "EUR", rates) == pytest.approx(100)      # pence -> GBP
    assert pf.convert(100, "JPY", "EUR", rates) is None                     # no cross rates


def test_asset_value():
    rates = {("EUR", "USD"): 1.25}
    assert pf.asset_value(_a("W"), 10.0, "USD", "EUR", rates) is None       # watch only
    v = pf.asset_value(_a("GOOG", holdings=10), 12.5, "USD", "EUR", rates)
    assert v.native == 125 and v.base_value == pytest.approx(100) and not v.reason
    v = pf.asset_value(_a("J", holdings=1), 100.0, "JPY", "EUR", rates)
    assert v.base_value is None and v.reason == "no EURJPY pair"
    v = pf.asset_value(_a("C", holdings=1), 100.0, "", "EUR", rates)
    assert v.base_value is None and v.reason == "no currency"
    v = pf.asset_value(_a("N", holdings=1), None, "EUR", "EUR", rates)
    assert v.base_value is None and v.reason == "no price"
    v = pf.asset_value(_a("Z", holdings=0), 5.0, "EUR", "EUR", rates)
    assert v.base_value == 0


def test_fx_holdings_value_in_base_currency():
    """1000 EUR held as EURCHF at 0.95: 950 CHF, back in EUR through the same pair."""
    assets = [_a("EURCHF", "fx", holdings=1000, currency="CHF")]
    rates = pf.build_rates(assets, {0: 0.95})
    v = pf.asset_value(assets[0], 0.95, "CHF", "EUR", rates)
    assert v.native == pytest.approx(950) and v.base_value == pytest.approx(1000)
    v = pf.asset_value(assets[0], 0.95, "CHF", "CHF", rates)    # base CHF: shown as CHF
    assert v.base_value == pytest.approx(950)


def test_total():
    V = pf.Value
    assert pf.total([None, None]) == (None, 0)
    vals = [V(1, 1, "EUR", 1, 100.0), V(1, 1, "JPY", 1, None, "x"), None, V(1, 1, "EUR", 1, 50.0)]
    assert pf.total(vals) == (150.0, 1)


def test_value_sort():
    V = pf.Value
    assets = [_a(s) for s in "ABCDE"]
    values = {0: None, 1: V(1, 1, "EUR", 1, 10.0), 2: V(1, 1, "JPY", 1, None, "x"),
              3: V(1, 1, "EUR", 1, 99.0), 4: V(1, 1, "EUR", 1, 10.0)}
    assert an.sort_indices(assets, {}, range(5), "value", values) == [3, 1, 4, 2, 0]
    assert an.sort_indices(assets, {}, [0, 2], "value", values) == [2, 0]
    assert an.sort_indices(assets, {}, [1, 0], "value") == [0, 1]          # no values: config


def test_formatting():
    assert pf.fmt_holdings(10) == "10"
    assert pf.fmt_holdings(0.25) == "0.25"
    assert pf.fmt_holdings(1234.5) == "1,234.5"
    assert pf.fmt_value(1702.1) == "1,702"
    assert pf.fit_value(1234567.0, 9) == "1,234,567"
    assert pf.fit_value(1234567.0, 8) == "1.2M"
    assert pf.fit_value(None, 3) == "-"


def test_list_layout():
    # no holdings: like 0.3.x, symbol + Chg %
    lay = pf.list_layout(["AAPL", "SAP.DE"], [None, None], 200)
    assert lay.value == 0 and lay.width == max(pf.LIST_AUTO_MIN_WIDTH, 6 + 6 + 1 + 8)
    # holdings: full symbol, value column with 2 cells of headroom
    lay = pf.list_layout(["VERYLONGSYMBOL", "A"], [123456.0, None], 200)
    assert lay.symbol == 14 and lay.value == len("123,456") + 2
    assert lay.width == 6 + 14 + 1 + 8 + 1 + 9 + 1 + 6
    # capped at 40 % of the terminal; the symbol gives way first
    lay = pf.list_layout(["X" * 30], [1.0e9], 80)
    assert lay.width == 32 and lay.value >= 5 and lay.symbol >= 4
    assert lay.symbol + 1 + 8 + 1 + lay.value + 1 + 6 == lay.width - 6
    # fixed width from config
    lay = pf.list_layout(["AAPL"], [10.0], 200, fixed=50)
    assert lay.width == 50 and lay.symbol + 1 + 8 + 1 + lay.value + 1 + 6 == 44


# ----------------------------------------------------------------- config
def _cfg(tmp_path, asset=None, general=None, ui=None):
    data = {"general": {"cache_path": str(tmp_path / "c.sqlite"), **(general or {})},
            "providers": {"y": {"type": "yahoo"}},
            "assets": [asset or {"symbol": "AAA"}]}
    if ui:
        data["ui"] = ui
    return parse_config(data)


def test_config_holdings(tmp_path):
    assert _cfg(tmp_path).assets[0].holdings is None
    assert _cfg(tmp_path, {"symbol": "A", "holdings": 10}).assets[0].holdings == 10.0
    assert _cfg(tmp_path, {"symbol": "A", "holdings": 0.5}).assets[0].holdings == 0.5
    assert _cfg(tmp_path, {"symbol": "A", "holdings": 0}).assets[0].holdings == 0.0
    a = _cfg(tmp_path, {"symbol": "X", "type": "fx", "provider_symbol": "EURCHF=X",
                        "holdings": 1000}).assets[0]
    assert a.holdings == 1000


@pytest.mark.parametrize("asset", [
    {"symbol": "A", "holdings": -1},
    {"symbol": "A", "holdings": True},
    {"symbol": "A", "holdings": "10"},
    {"symbol": "GOLD", "type": "fx", "holdings": 1},          # base currency unknown
])
def test_config_holdings_invalid(tmp_path, asset):
    with pytest.raises(ConfigError):
        _cfg(tmp_path, asset)


def test_config_base_currency_and_ui(tmp_path):
    cfg = _cfg(tmp_path)
    assert cfg.base_currency == "EUR" and cfg.ui.list_width is None and not cfg.ui.start_private
    cfg = _cfg(tmp_path, general={"base_currency": "chf"},
               ui={"list_width": 50, "start_private": True, "default_sort": "value"})
    assert cfg.base_currency == "CHF" and cfg.ui.list_width == 50 and cfg.ui.start_private
    assert cfg.ui.default_sort == "value"


@pytest.mark.parametrize("general,ui", [
    ({"base_currency": "EURO"}, None),
    ({"base_currency": 1}, None),
    (None, {"list_width": 10}),
    (None, {"list_width": "50"}),
    (None, {"start_private": "yes"}),
])
def test_config_invalid_new_settings(tmp_path, general, ui):
    with pytest.raises(ConfigError):
        _cfg(tmp_path, general=general, ui=ui)


def test_share_and_formatting():
    V = pf.Value
    assert pf.share(V(1, 1, "EUR", 1, 150.0), 1000.0) == pytest.approx(15.0)
    assert pf.share(V(1, 1, "JPY", 1, None, "x"), 1000.0) is None
    assert pf.share(None, 1000.0) is None and pf.share(V(1, 1, "EUR", 1, 0.0), 0.0) is None
    assert pf.fmt_share(15.27) == "15.3%" and pf.fmt_share(0.01) == "<0.1%"
    assert pf.fmt_share(0.0) == "0.0%" and pf.fmt_share(None) == "-"
    assert pf.fmt_signed_value(1240.4) == "+1,240" and pf.fmt_signed_value(-3) == "-3"


def test_rate_used_and_scope_value():
    rates = {("EUR", "USD"): 1.25, ("CHF", "EUR"): 1.05}
    assert pf.rate_used("USD", "EUR", rates) == ("EURUSD", 1.25)
    assert pf.rate_used("CHF", "EUR", rates) == ("CHFEUR", 1.05)
    assert pf.rate_used("EUR", "EUR", rates) is None and pf.rate_used("JPY", "EUR", rates) is None
    v = pf.Value(10, 12.5, "USD", 125.0, 100.0)
    assert pf.scope_value(v, 10.0, "EUR", rates) == pytest.approx(80.0)   # 10 x 10 USD / 1.25
    assert pf.scope_value(v, None, "EUR", rates) is None
    assert pf.scope_value(None, 10.0, "EUR", rates) is None


def test_list_header():
    lay = pf.ListLayout(40, 8, 7)
    h = pf.list_header(lay, "1D")
    assert h.startswith("Symbol") and h.endswith("Share")
    assert len(h) == 8 + 1 + 8 + 1 + 7 + 1 + 6
    assert pf.list_header(pf.ListLayout(24, 9, 0), "YTD") == "Symbol       YTD %"
