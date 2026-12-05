from __future__ import annotations

import pytest

from asset_vwr.config import parse_config


@pytest.fixture
def cfg(tmp_path):
    data = {
        "general": {"cache_path": str(tmp_path / "cache.sqlite")},
        "providers": {"fake": {"type": "fakeprov:FakeProvider", "intervals": ["1d", "5m"]}},
        "assets": [
            {"symbol": "AAA", "type": "stock", "provider": "fake"},
            {"symbol": "BBB", "type": "etf", "provider": "fake"},
            {"symbol": "COIN", "type": "crypto", "provider": "fake"},
        ],
    }
    return parse_config(data, tmp_path / "config.toml")
