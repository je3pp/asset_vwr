"""Provider registry.

Providers are referenced by ``type`` in the config. A type is either a key of
``REGISTRY`` or a ``"package.module:ClassName"`` path for out-of-tree plugins.
Modules are imported lazily so the viewer never imports provider code (D-003).
"""
from __future__ import annotations

import importlib
from typing import Any, Dict, Optional

from .base import Provider, ProviderError

REGISTRY: Dict[str, str] = {
    "yahoo": "asset_vwr.providers.yahoo:YahooProvider",
    "csv": "asset_vwr.providers.csv_file:CsvProvider",       # local CSV files (D-030)
    # "scraper": "asset_vwr.providers.scraper:ScraperProvider",   # planned
}


def load_provider_class(type_: str) -> type:
    target = REGISTRY.get(type_, type_)
    if ":" not in target:
        raise ProviderError(f"unknown provider type '{type_}' (known: {', '.join(REGISTRY)})")
    mod_name, cls_name = target.split(":", 1)
    try:
        mod = importlib.import_module(mod_name)
    except ImportError as exc:
        raise ProviderError(f"cannot import provider '{type_}': {exc}") from exc
    cls = getattr(mod, cls_name, None)
    if cls is None or not (isinstance(cls, type) and issubclass(cls, Provider)):
        raise ProviderError(f"{target} is not a Provider subclass")
    return cls


def create_provider(name: str, type_: str, options: Optional[Dict[str, Any]] = None) -> Provider:
    return load_provider_class(type_)(name, options or {})


__all__ = ["Provider", "ProviderError", "REGISTRY", "create_provider", "load_provider_class"]
