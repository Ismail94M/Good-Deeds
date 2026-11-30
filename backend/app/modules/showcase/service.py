"""Public interface of the showcase module (docs/M6C-DESIGN.md D126).

Nobody imports ``showcase`` (enforced by ``tests/test_architecture.py``): it reacts to other
modules only through the events its handlers subscribe to. This file gathers the module's own
operations for its router, handlers and jobs.
"""

from app.modules.showcase._limits import ShowcaseConfig, load_showcase
from app.modules.showcase.events import ShowcaseShareCreated, ShowcaseShareRevoked

__all__ = [
    "ShowcaseConfig",
    "ShowcaseShareCreated",
    "ShowcaseShareRevoked",
    "load_showcase",
]
