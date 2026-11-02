"""Kennzeichen: insgesamt höchstens 8 Zeichen.

Ergänzt den CHECK aus Migration 0001. Unterscheidungszeichen, Erkennungsnummer
und ein Zusatz E/H zählen mit, Leerzeichen nicht. Dieselbe Regel gilt im Client
(kennzeichen_client.kennzeichen).

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-02
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0005"
down_revision: Union[str, Sequence[str], None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE eintrag ADD CONSTRAINT eintrag_kennzeichen_laenge CHECK (
            length(replace(kennzeichen, ' ', '')) <= 8
        );
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE eintrag DROP CONSTRAINT eintrag_kennzeichen_laenge;")
