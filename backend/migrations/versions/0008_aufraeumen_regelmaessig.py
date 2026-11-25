"""Löschmarker regelmäßig aufräumen, angestoßen vom Server (NFA-03).

Bisher konnte nur der Betreiber loeschmarker_aufraeumen(p_frist) aufrufen. Damit
der Server selbst täglich aufräumen kann, ohne mehr Rechte zu bekommen, gibt es
eine zweite Funktion OHNE Parameter: Sie räumt immer mit der festen Frist von
30 Tagen auf und läuft mit den Rechten ihres Eigentümers (SECURITY DEFINER).
app_user darf nur diese ausführen. Mehrfach aufgerufen ändert sie nichts weiter;
eine kürzere Frist, die Löschungen vor dem Abgleich aller Geräte verwerfen
würde, kann app_user weiterhin nicht wählen.

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-25
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0008"
down_revision: Union[str, Sequence[str], None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION loeschmarker_aufraeumen_regelmaessig()
            RETURNS integer
            LANGUAGE sql
            SECURITY DEFINER
            SET search_path = public, pg_temp
            AS $$ SELECT loeschmarker_aufraeumen(interval '30 days') $$;
        REVOKE ALL ON FUNCTION loeschmarker_aufraeumen_regelmaessig() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION loeschmarker_aufraeumen_regelmaessig() TO app_user;
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION loeschmarker_aufraeumen_regelmaessig();")
