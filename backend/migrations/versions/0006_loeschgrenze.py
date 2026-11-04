"""Löschgrenze und Aufräumen alter Löschmarker (Abschnitt 4.3.3, NFA-03).

Löschmarker bleiben 30 Tage erhalten und werden dann endgültig entfernt. Die
Löschgrenze hält fest, bis zu welchem Zeitpunkt aufgeräumt wurde:
- Operationen mit einem Zeitpunkt davor lehnt der Sync ab.
- Liegt der Stand eines Geräts davor, liefert der Pull den vollständigen Stand.

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-04
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0006"
down_revision: Union[str, Sequence[str], None] = "0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        -- Genau eine Zeile. grenze NULL: Es wurde noch nie aufgeräumt.
        -- Enthält keine personenbezogenen Daten, daher ohne RLS; app_user darf
        -- nur lesen.
        CREATE TABLE loeschgrenze (
            id     integer PRIMARY KEY CHECK (id = 1),
            grenze timestamptz
        );
        INSERT INTO loeschgrenze (id) VALUES (1);
        GRANT SELECT ON loeschgrenze TO app_user;

        -- Entfernt Einträge, die seit mehr als p_frist gelöscht und seitdem nicht
        -- neu erfasst wurden, und zieht die Löschgrenze nach. Gedacht für einen
        -- regelmäßigen Aufruf durch den Betreiber (z. B. täglich), nicht für die API:
        -- app_user darf sie nicht ausführen.
        CREATE FUNCTION loeschmarker_aufraeumen(p_frist interval DEFAULT interval '30 days')
            RETURNS integer
            LANGUAGE plpgsql
            AS $$
            DECLARE
                v_grenze timestamptz := now() - p_frist;
                v_anzahl integer;
            BEGIN
                -- GREATEST übergeht NULL; die Grenze wandert nur nach vorn.
                UPDATE loeschgrenze SET grenze = GREATEST(grenze, v_grenze) WHERE id = 1;

                DELETE FROM eintrag
                WHERE geloescht_am < v_grenze
                  AND (zuletzt_erfasst_am IS NULL OR zuletzt_erfasst_am < geloescht_am);
                GET DIAGNOSTICS v_anzahl = ROW_COUNT;
                RETURN v_anzahl;
            END
            $$;
        REVOKE ALL ON FUNCTION loeschmarker_aufraeumen(interval) FROM PUBLIC;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP FUNCTION loeschmarker_aufraeumen(interval);
        DROP TABLE loeschgrenze;
        """
    )
