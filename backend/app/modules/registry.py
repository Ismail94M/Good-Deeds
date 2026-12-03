"""The list of feature modules. Each lives in app/modules/<name>/.

A module may provide:
  - router.py   with `router: APIRouter`   (mounted under /api), and optionally
                `root_router: APIRouter` (mounted at the root; only showcase's public
                share page `/s/{code}`, M6C D128)
  - models.py   SQLAlchemy models          (imported so Alembic sees them)
  - handlers.py event subscribers          (imported so the worker registers them)
  - jobs.py     background and periodic jobs

Modules talk to each other only through another module's service.py or through events.
"""

import importlib
import importlib.util

from fastapi import APIRouter

MODULES: list[str] = [
    "identity",
    "deeds",  # M2: deeds, scans, same-act groups, invites, self-logs
    "media",  # M3: photo uploads, pipeline, photo reports and decisions
    "feed",  # M3: feed projection, likes, comments, saves, shares, follows, Top
    "scoring",  # M4: points ledger, leaderboards, Kindness Hero titles, badges, tier
    "fraud",  # M5: detectors, flag cases, prize holds, review, notices and appeals
    "notifications",  # M6A: in-app notifications, preferences, mutes, network fan-out
    "showcase",  # M6C: achievement share cards, the public /s/{code} page, LinkedIn sharing
    "geo",  # M6d: anonymous geographic map of verified deeds, stats and area-wise rankings
    "seo",  # SEO: public Bangalore impact page, sitemap.xml and robots.txt (root_router)
]

_OPTIONAL_PARTS = ("models", "handlers", "jobs")


def _import_if_exists(name: str) -> object | None:
    if importlib.util.find_spec(name) is None:
        return None
    return importlib.import_module(name)


def load_modules() -> None:
    """Import every module's models and handlers."""
    for module in MODULES:
        for part in _OPTIONAL_PARTS:
            _import_if_exists(f"app.modules.{module}.{part}")


def module_routers() -> list[APIRouter]:
    routers: list[APIRouter] = []
    for module in MODULES:
        mod = _import_if_exists(f"app.modules.{module}.router")
        if mod is not None:
            routers.append(mod.router)  # type: ignore[attr-defined]
    return routers


def module_root_routers() -> list[APIRouter]:
    """Routers a module serves outside ``/api`` (``root_router`` in its router.py)."""
    routers: list[APIRouter] = []
    for module in MODULES:
        mod = _import_if_exists(f"app.modules.{module}.router")
        root = getattr(mod, "root_router", None) if mod is not None else None
        if isinstance(root, APIRouter):
            routers.append(root)
    return routers
