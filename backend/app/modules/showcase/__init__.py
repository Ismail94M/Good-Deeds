"""Achievement showcase and LinkedIn sharing (M6C, docs/M6C-DESIGN.md D126 to D136).

A member chooses verified achievements (deed count, tier, badges, finalised titles) and creates a
public, revocable share page ``/s/{code}`` with a server-rendered card image. May import
``app.core``, ``identity.service``, ``deeds.service``, ``scoring.service`` and, from
``media.service``, only the profile-picture names allowed in ``tests/test_architecture.py``.
Never ``feed``, ``fraud`` or ``notifications``. Nobody imports ``showcase``.
"""
