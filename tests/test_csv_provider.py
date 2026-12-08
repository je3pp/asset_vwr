"""CSV file provider (D-030). No network; files are written to tmp_path."""
from __future__ import annotations

import calendar
from datetime import datetime, timezone
from pathlib import Path

import pytest

from asset_vwr import collector
from asset_vwr.cache import Cache
from asset_vwr.config import parse_config
from asset_vwr.models import Asset
from asset_vwr.providers import ProviderError, create_provider
from asset_vwr.providers.csv_file import parse_csv

EXAMPLES = Path(__file__).resolve().parents[1] / "src" / "asset_vwr" / "examples"


def ts(y, m, d):
    return calendar.timegm((y, m, d, 0, 0, 0))


def test_comma_file_all_columns_any_order_and_case():
    text = ("# comment\n\nClose,DATE,Volume,open,High,low,extra\n"
            "101.5,2026-01-02,1000,100,102,99,x\n"
            "100.0,2026-01-01,,99,101,98,y\n")
    bars = parse_csv(text, "F")
    assert [b.ts for b in bars] == [ts(2026, 1, 1), ts(2026, 1, 2)]     # sorted by date
    b = bars[1]
    assert (b.symbol, b.interval, b.open, b.high, b.low, b.close, b.volume) == \
        ("F", "1d", 100.0, 102.0, 99.0, 101.5, 1000.0)
    assert bars[0].volume is None                                        # empty cell


def test_semicolon_decimal_comma_auto_and_close_only():
    bars = parse_csv("\ufeffDate;Close\n2026-03-01;412000,50\n", "H")    # Excel BOM
    assert len(bars) == 1 and bars[0].close == 412000.5 and bars[0].open is None


def test_duplicate_date_last_row_wins():
    bars = parse_csv("date,close\n2026-01-01,1\n2026-01-01,2\n", "X")
    assert len(bars) == 1 and bars[0].close == 2.0


@pytest.mark.parametrize("text,msg", [
    ("", "no header row"),
    ("# only a comment\n", "no header row"),
    ("day,price\n2026-01-01,1\n", "missing column(s) date, close"),
    ("date,close\n01.02.2026,1\n", ":2: bad date"),
    ("date,close\n2026-01-01,abc\n", ":2: bad number in column close"),
    ("date,close\n\n# c\n2026-01-01,\n", ":4: close is empty"),               # physical line no
    ("date;close\n2026-01-01;1.5\n", "bad number"),            # ';' file -> decimal comma
    ("date,close\n2026-01-01,nan\n", "bad number"),
])
def test_parse_errors(text, msg):
    with pytest.raises(ProviderError, match=None) as ei:
        parse_csv(text, "X", "f.csv")
    assert msg in str(ei.value) and str(ei.value).startswith("f.csv")


def test_decimal_point_rejects_comma_instead_of_guessing():
    # "1,5" with decimal "." must fail, not become 15
    with pytest.raises(ProviderError):
        parse_csv('date,close\n2026-01-01,"1,5"\n', "X", decimal=".")
    assert parse_csv("date;close\n2026-01-01;1.5\n", "X", decimal=".")[0].close == 1.5


def test_provider_options_and_files(tmp_path):
    (tmp_path / "A.csv").write_text("date,close\n2026-01-01,1\n2026-02-01,2\n")
    (tmp_path / "other name.csv").write_text("date,close\n2026-01-01,3\n")
    p = create_provider("csv", "csv", {"dir": str(tmp_path), "files": {"B": "other name.csv"}})
    assert len(p.fetch_bars(Asset("A", "csv"), "1d", None)) == 2
    assert p.fetch_bars(Asset("B", "csv"), "1d", None)[0].close == 3.0
    start = datetime(2026, 1, 15, 13, 0, tzinfo=timezone.utc)
    assert [b.close for b in p.fetch_bars(Asset("A", "csv"), "1d", start)] == [2.0]
    with pytest.raises(ProviderError, match="only '1d'"):
        p.fetch_bars(Asset("A", "csv"), "5m", None)
    with pytest.raises(ProviderError, match="file not found"):
        p.fetch_bars(Asset("MISSING", "csv"), "1d", None)
    # provider_symbol picks the file name
    assert len(p.fetch_bars(Asset("ALIAS", "csv", provider_symbol="A"), "1d", None)) == 2
    assert p.fetch_quote(Asset("A", "csv")) is None
    q = create_provider("csv", "csv", {"dir": str(tmp_path), "currency": "EUR"}) \
        .fetch_quote(Asset("A", "csv", name="My A"))
    assert (q.currency, q.name, q.price) == ("EUR", "My A", None)


@pytest.mark.parametrize("opts", [{}, {"dir": "x", "delimiter": "|"},
                                  {"dir": "x", "decimal": "x"},
                                  {"dir": "x", "delimiter": ",", "decimal": ","}])
def test_provider_bad_options(opts):
    with pytest.raises(ProviderError):
        create_provider("csv", "csv", opts)


def test_shipped_examples_load():
    p = create_provider("csv", "csv", {"dir": str(EXAMPLES)})
    fund = p.fetch_bars(Asset("DEMOFUND", "csv"), "1d", None)
    house = p.fetch_bars(Asset("DEMOHOUSE", "csv"), "1d", None)
    assert len(fund) > 200 and all(b.open is not None and b.volume for b in fund)
    assert len(house) >= 30 and all(b.open is None for b in house)
    assert 300000 < house[-1].close < 600000                    # decimal comma read right


def test_collector_with_csv_provider(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "MYFUND.csv").write_text("date,close\n2026-01-01,10\n2026-01-02,11\n")
    cfg = parse_config({
        "general": {"cache_path": str(tmp_path / "c.sqlite")},
        "providers": {"csv": {"type": "csv", "options": {"dir": str(data)}}},
        "assets": [{"symbol": "MYFUND", "provider": "csv", "type": "etf"},
                   {"symbol": "NOFILE", "provider": "csv"}],
    })
    assert cfg.providers["csv"].intervals == ["1d"]            # default for type csv
    assert collector.run(cfg) == 1                             # NOFILE fails, MYFUND loads
    # edit the file: a corrected value and a new day; re-run replaces / adds
    (data / "MYFUND.csv").write_text("date,close\n2026-01-01,10\n2026-01-02,12\n2026-01-05,13\n")
    assert collector.run(cfg, only=["csv"], assets=["MYFUND"]) == 0
    c = Cache.open_ro(cfg.cache_path)
    assert [b.close for b in c.bars("csv", "MYFUND", "1d")] == [10.0, 12.0, 13.0]
    st = c.provider_status("csv")
    c.close()
    assert st.errors == 0 and st.ok == 1                       # last run: the partial -a run
