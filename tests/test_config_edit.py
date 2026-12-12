"""config_edit: read, check, render and save the [[assets]] tables (D-044 ... D-048)."""
import os

import pytest

from asset_vwr import config_edit as ce
from asset_vwr.cli import example_config
from asset_vwr.config import load_config

PROV = ["yahoo"]


def _rows():
    return ce.read_rows(example_config(), PROV)


def test_read_rows_defaults():
    rows = _rows()
    assert [r.symbol for r in rows][:3] == ["SAP.DE", "EBS.VI", "AAPL"]
    aapl = rows[2]
    assert aapl.holdings == "10" and aapl.type == "stock" and aapl.provider == "yahoo"
    assert aapl.orig == 2 and aapl.orig_symbol == "AAPL" and not aapl.renamed
    btc = rows[4]
    assert btc.provider_symbol == "BTC-EUR" and btc.holdings == ""
    # missing type / provider show the defaults
    r = ce.read_rows('[providers.a]\n[providers.b]\n[[assets]]\nsymbol = "X"\n', ["a", "b"])[0]
    assert r.type == "stock" and r.provider == "a"


def test_render_unchanged_is_identical():
    src = example_config()
    assert ce.render(src, _rows(), PROV) == src
    crlf = src.replace("\n", "\r\n")
    assert ce.render(crlf, ce.read_rows(crlf, PROV), PROV) == crlf


def test_render_keeps_comments_and_writes_only_changes():
    src = example_config()
    rows = _rows()
    rows[2].holdings = "12"
    rows[2].name = "Apple"
    out = ce.render(src, rows, PROV)
    assert "holdings = 12                # example: 10 shares" in out   # comment kept
    assert 'name = "Apple"' in out
    assert out.count("\n") == src.count("\n") + 1                      # one new line only
    assert ce.validate(out, None) is None


def test_render_add_delete_reorder():
    src = example_config()
    rows = _rows()
    del rows[1]                                                         # EBS.VI
    rows.insert(0, rows.pop())                                          # EURGBP first
    rows.append(ce.EditRow(symbol="NEW.DE", type="etf", provider="yahoo", holdings="0,5"))
    out = ce.render(src, rows, PROV)
    cfg_syms = [a.symbol for a in _cfg(out).assets]
    assert cfg_syms == ["EURGBP", "SAP.DE", "AAPL", "VWCE.DE", "BTC", "EURUSD", "EURCHF",
                        "NEW.DE"]
    assert "EBS.VI" not in out
    assert "holdings = 0.5" in out                                      # decimal comma read
    # the commented csv block after the last asset stays at the end of the file
    assert out.rstrip().endswith('# provider = "csv"')
    assert out.index("NEW.DE") < out.index("# [providers.csv]")
    # the FX comment block keeps its position in the list (after the 5th asset)
    assert out.index("# FX pairs") < out.index('symbol = "EURUSD"')
    # untouched parts outside the assets are kept
    assert out.split("[[assets]]")[0] == src.split("[[assets]]")[0]


def _cfg(text):
    from asset_vwr.config import parse_config
    import sys
    if sys.version_info >= (3, 11):
        import tomllib
    else:
        import tomli as tomllib
    return parse_config(tomllib.loads(text))


def test_render_clear_optional_field_removes_key():
    src = example_config()
    rows = _rows()
    rows[4].provider_symbol = ""                                        # BTC
    rows[1].name = ""                                                   # EBS.VI
    out = ce.render(src, rows, PROV)
    assert 'provider_symbol = "BTC-EUR"' not in out and "Erste Group" not in out


def test_render_new_file_without_assets_and_delete_all():
    t = '[providers.y]\ntype = "yahoo"\n'
    out = ce.render(t, [ce.EditRow(symbol="A", provider="y", type="etf")], ["y"])
    assert out.startswith(t) and '[[assets]]\nsymbol = "A"\ntype = "etf"\nprovider = "y"\n' in out
    src = example_config()
    out = ce.render(src, [], PROV)
    assert "[[assets]]\nsymbol" not in out and "# [providers.csv]" in out
    assert ce.validate(out, None) is None


def test_inline_assets_refused():
    with pytest.raises(ce.EditError):
        ce.read_rows('assets = [{symbol = "A"}]\n[providers.y]\n', ["y"])


@pytest.mark.parametrize("row, msg", [
    (dict(symbol=""), "symbol is required"),
    (dict(symbol="A B"), "spaces"),
    (dict(symbol="A", provider="nope"), "unknown provider"),
    (dict(symbol="A", currency="EURO"), "3-letter"),
    (dict(symbol="A", type="fx"), "needs a currency"),
    (dict(symbol="A", holdings="-1"), ">= 0"),
    (dict(symbol="A", holdings="ten"), ">= 0"),
    (dict(symbol="A", decimals="11"), "0..10"),
    (dict(symbol="A", decimals="1.5"), "0..10"),
])
def test_check_rows_errors(row, msg):
    r = ce.EditRow(**dict(dict(provider="y"), **row))
    errs = ce.check_rows([r], ["y"])
    assert errs and msg in errs[0]


def test_check_rows_ok_and_duplicates():
    ok = [ce.EditRow(symbol="A", provider="y", holdings="1_000"),
          ce.EditRow(symbol="EURUSD", provider="y", type="fx", currency="USD"),
          ce.EditRow(symbol="GB", provider="y", currency="GBp", decimals="0")]
    assert ce.check_rows(ok, ["y"]) == []
    dup = [ce.EditRow(symbol="A", provider="y"), ce.EditRow(symbol="A", provider="y")]
    assert "twice" in ce.check_rows(dup, ["y"])[0]
    assert ce.check_rows([ce.EditRow(symbol="A", provider="y"),
                          ce.EditRow(symbol="A", provider="z")], ["y", "z"]) == []


def test_validate_uses_parse_config():
    src = example_config()
    rows = _rows()
    rows.append(ce.EditRow(symbol="XX", type="fx", currency="USD", holdings="5",
                           provider="yahoo"))                           # no recognisable pair
    err = ce.validate(ce.render(src, rows, PROV), None)
    assert err and "fx holdings" in err


def test_renamed():
    rows = _rows()
    rows[0].symbol = "SAP.F"
    assert rows[0].renamed and not rows[1].renamed
    assert not ce.EditRow(symbol="NEW").renamed                         # new, not renamed


def test_csv_warnings(tmp_path):
    (tmp_path / "HAVE.csv").write_text("date,close\n2026-01-02,1\n")
    rows = [ce.EditRow(symbol="HAVE", provider="c"), ce.EditRow(symbol="MISS", provider="c"),
            ce.EditRow(symbol="Y", provider="y")]
    w = ce.csv_warnings(rows, {"c": "csv", "y": "yahoo"}, {"c": {"dir": str(tmp_path)}})
    assert len(w) == 1 and "MISS" in w[0] and "not found" in w[0]
    w = ce.csv_warnings(rows[:1], {"c": "csv"}, {"c": {}})
    assert "no 'dir'" in w[0]


def test_save_atomic_backup_and_conflict(tmp_path):
    p = tmp_path / "config.toml"
    src = example_config()
    p.write_text(src, encoding="utf-8")
    os.chmod(p, 0o600)
    rows = _rows()
    rows[0].name = "SAP SE"
    new = ce.render(src, rows, PROV)
    assert ce.save(p, src, new) == p.resolve()
    assert ce.read_text(p) == new and ce.read_text(ce.backup_path(p)) == src
    assert not (tmp_path / "config.toml.tmp").exists()
    if os.name != "nt":
        assert (p.stat().st_mode & 0o777) == 0o600                      # mode kept
    assert load_config(p).assets[0].name == "SAP SE"
    with pytest.raises(ce.ConflictError):                               # changed on disk
        ce.save(p, src, src)
    assert ce.read_text(p) == new


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_save_through_symlink(tmp_path):
    real = tmp_path / "dotfiles" / "config.toml"
    real.parent.mkdir()
    src = example_config()
    real.write_text(src, encoding="utf-8")
    link = tmp_path / "config.toml"
    link.symlink_to(real)
    ce.save(link, src, src + "# x\n")
    assert link.is_symlink() and real.read_text().endswith("# x\n")
