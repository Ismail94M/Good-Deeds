"""Public interface of the geo module.

The map, stats and ranking reads are HTTP-only (see ``router.py``); no other module imports geo
today. This surface exposes only the config loader for tests and future consumers.
"""

from app.modules.geo._limits import GeoConfig, load_geo

__all__ = ["GeoConfig", "load_geo"]
