"""shared_device detector (PT-004)

Adds the ``shared_device`` fraud case type (star farming: a doer whose counted QR verifications
cluster on one device / network across several reporters) and its config.

- ``flag_cases.type`` CHECK gains ``shared_device``.
- ``fraud`` config: next version = latest plus ``detectors_enabled.shared_device = true``,
  ``hold_on_open.shared_device = false`` (PO principle 1: opening a case holds nothing, D80),
  and a ``shared_device`` block (``window_days`` 30, ``min_distinct_reporters`` 3). Appended only
  if the latest version lacks the block, so it is safe to re-run.

Downgrade restores the CHECK (refusing while ``shared_device`` cases exist) and appends a config
version without the block.

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-01 01:00:00

"""

import json
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0037"
down_revision: str | Sequence[str] | None = "0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NS = "fraud"
CHECK = "ck_flag_cases_flag_case_type"
CASE_TYPES = ("reciprocal", "ring", "concentration", "invite_anomaly", "content")
NEW_TYPE = "shared_device"
SHARED_DEVICE_RULES: dict[str, Any] = {"window_days": 30, "min_distinct_reporters": 3}

UP_REASON = "PT-004: shared_device detector (device/network concentration) enabled"
DOWN_REASON = "Rollback of 0037: shared_device detector removed"

_LATEST = (
    "FROM config_versions AS latest "
    "WHERE latest.namespace = CAST(:namespace AS varchar) "
    "AND latest.version = (SELECT max(version) FROM config_versions "
    "WHERE namespace = CAST(:namespace AS varchar)) "
)


def _type_check(values: Sequence[str]) -> None:
    op.drop_constraint(op.f(CHECK), "flag_cases", type_="check")
    listed = ", ".join(f"'{v}'" for v in values)
    op.create_check_constraint(op.f(CHECK), "flag_cases", f"type IN ({listed})")


def upgrade() -> None:
    _type_check((*CASE_TYPES, NEW_TYPE))
    # Add the block + the two map keys in one new version, only if not already present.
    op.get_bind().execute(
        sa.text(
            "INSERT INTO config_versions (namespace, version, values, reason, created_by) "
            "SELECT latest.namespace, latest.version + 1, "
            "jsonb_set("
            "  jsonb_set("
            "    jsonb_set(latest.values, '{shared_device}', CAST(:rules AS jsonb)), "
            "    '{detectors_enabled,shared_device}', 'true'::jsonb), "
            "  '{hold_on_open,shared_device}', 'false'::jsonb), "
            ":reason, NULL " + _LATEST + "AND NOT (latest.values ? 'shared_device')"
        ),
        {"namespace": NS, "rules": json.dumps(SHARED_DEVICE_RULES), "reason": UP_REASON},
    )


def downgrade() -> None:
    exists = op.get_bind().scalar(
        sa.text(f"SELECT EXISTS (SELECT 1 FROM flag_cases WHERE type = '{NEW_TYPE}')")
    )
    if exists:
        raise RuntimeError(f"flag_cases has '{NEW_TYPE}' rows; they can't be kept below 0037")
    _type_check(CASE_TYPES)
    op.get_bind().execute(
        sa.text(
            "INSERT INTO config_versions (namespace, version, values, reason, created_by) "
            "SELECT latest.namespace, latest.version + 1, "
            "(((latest.values - 'shared_device') "
            "  #- '{detectors_enabled,shared_device}') "
            "  #- '{hold_on_open,shared_device}'), "
            ":reason, NULL " + _LATEST + "AND (latest.values ? 'shared_device')"
        ),
        {"namespace": NS, "reason": DOWN_REASON},
    )
