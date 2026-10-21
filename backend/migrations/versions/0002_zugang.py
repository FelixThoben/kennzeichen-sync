"""Tabelle für Anmelde-Tokens.

Gespeichert wird nur der SHA-256-Hash des Tokens, nie das Token selbst.

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-21
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0002"
down_revision: Union[str, Sequence[str], None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE zugang (
            token_hash  bytea PRIMARY KEY,
            nutzer_id   uuid NOT NULL REFERENCES nutzer (id),
            erstellt_am timestamptz NOT NULL DEFAULT now()
        );
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE zugang;")
