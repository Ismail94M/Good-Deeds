"""M6d — Geographic Intelligence & Visualization (docs/M6D-DESIGN.md).

An anonymous map of verified good-deed activity (scatter, clusters, heatmap), geographic stats
and area-wise rankings. Full anonymity is a code invariant: a map point is a verified deed,
never a person; no contributor identity and no true deed coordinate is ever exposed or
reconstructable (Revision 2026-12-02). This module composes ``deeds.service`` (geometry) and
``feed.service`` (public-visibility gate); it owns no identity and joins no user tables.
"""
