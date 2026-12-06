"""News search helpers ('n', D-024). No browser is ever started."""
import pytest

from asset_vwr import news
from asset_vwr.config import ConfigError, parse_config
from asset_vwr.models import Asset


def test_query_name_and_symbol():
    a = Asset("EBS.VI", "y", name="Erste Group")
    assert news.build_query(a, "Erste Group") == "Erste Group EBS.VI news current price"
    assert news.build_query(Asset("X", "y"), "") == "X news current price"     # no name
    assert news.build_query(Asset("AAPL", "y"), "aapl") == "AAPL news current price"  # no dup
    fx = Asset("EURUSD", "y", type="fx", provider_symbol="EURUSD=X")
    assert news.build_query(fx, "Euro / US Dollar", "{provider_symbol} {type}") == "EURUSD=X fx"


def test_url_encoding():
    q = news.build_query(Asset("SAP.DE", "y"), "AT&T / R&D")
    url = news.build_url(q)
    assert url == "https://www.google.com/search?q=AT%26T+%2F+R%26D+SAP.DE+news+current+price"
    assert news.build_url("a b", "https://duckduckgo.com/?q={query}&ia=news") == \
        "https://duckduckgo.com/?q=a+b&ia=news"


def test_query_template_check():
    assert news.check_query_template(news.DEFAULT_NEWS_QUERY) is None
    assert "unknown placeholder" in news.check_query_template("{nme} news")
    assert "malformed" in news.check_query_template("{name news")


@pytest.mark.parametrize("env,platform,desktop,suspend", [
    ({}, "win32", True, False),
    ({}, "darwin", True, False),
    ({}, "linux", False, False),                                  # SSH / headless / plain WSL
    ({"DISPLAY": ":0"}, "linux", True, False),
    ({"WAYLAND_DISPLAY": "wayland-0"}, "linux", True, False),
    ({"BROWSER": "explorer.exe"}, "linux", True, True),           # WSL without WSLg
    ({"BROWSER": "firefox", "DISPLAY": ":0"}, "linux", True, False),
    ({"BROWSER": "explorer.exe", "DISPLAY": ":0", "WSL_DISTRO_NAME": "Ubuntu"}, "linux", True, True),
    ({"DISPLAY": ":0", "WSL_DISTRO_NAME": "Ubuntu"}, "linux", True, False),  # WSLg, xdg-open
    ({"BROWSER": "lynx"}, "darwin", True, False),
])
def test_desktop_detection(env, platform, desktop, suspend):
    assert news.has_desktop(env, platform) is desktop
    assert news.needs_suspend(env, platform) is suspend


def test_open_in_browser_failure(monkeypatch):
    monkeypatch.setattr(news.webbrowser, "open", lambda url, new=0: False)
    assert news.open_in_browser("https://x") is False

    def boom(url, new=0):
        raise OSError("broken $BROWSER")
    monkeypatch.setattr(news.webbrowser, "open", boom)
    assert news.open_in_browser("https://x") is False


def test_config_defaults_and_validation():
    base = {"providers": {"y": {}}}
    ui = parse_config(base).ui
    assert ui.news_url == "https://www.google.com/search?q={query}"
    assert ui.news_query == "{name} {symbol} news current price"
    custom = parse_config(dict(base, ui={"news_url": "https://duckduckgo.com/?q={query}",
                                         "news_query": "{symbol} news"})).ui
    assert custom.news_url.startswith("https://duckduckgo") and custom.news_query == "{symbol} news"
    for bad in ({"news_url": "https://www.google.com/search"},          # no {query}
                {"news_url": "file:///etc/passwd?{query}"},              # not http(s)
                {"news_query": "{nme} news"}):
        with pytest.raises(ConfigError):
            parse_config(dict(base, ui=bad))


def test_run_browser_env(tmp_path):
    """$BROWSER entries: args allowed, %s replaced, exit code ignored, missing skipped."""
    import os
    import sys
    out = tmp_path / "out.txt"
    script = tmp_path / "fakebrowser.py"
    script.write_text("import sys\nopen(sys.argv[1], 'a').write(' '.join(sys.argv[2:]) + '\\n')\n"
                      "sys.exit(1)\n")                                # like explorer.exe
    base = f"{sys.executable} {script} {out}"
    assert news.run_browser_env("https://x/?q=a+b", {"BROWSER": base}) is True
    assert news.run_browser_env("U", {"BROWSER": base + " --new %s"}) is True
    missing = str(tmp_path / "no-such-browser")
    assert news.run_browser_env("V", {"BROWSER": missing + os.pathsep + base}) is True
    assert out.read_text().splitlines() == ["https://x/?q=a+b", "--new U", "V"]
    assert news.run_browser_env("W", {"BROWSER": missing}) is False
    assert news.run_browser_env("W", {}) is False

