"""Tabellen nach dem relationalen Schema anlegen.

Rollen und Row-Level-Security folgen in einer eigenen Migration.

Revision ID: 0001
Revises:
Create Date: 2026-10-21
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0001"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE nutzer (
            id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            anzeigename text NOT NULL
                        CHECK (length(trim(anzeigename)) BETWEEN 1 AND 50)
        );

        -- Die App erzeugt die ID offline selbst; der Default greift nur,
        -- wenn keine ID mitgeschickt wird (z. B. in Tests).
        CREATE TABLE sammlung (
            id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            kriterium    text NOT NULL CHECK (kriterium ~ '^[A-Z]{1,2}$'),
            bezeichnung  text NOT NULL
                         CHECK (length(trim(bezeichnung)) BETWEEN 1 AND 100),
            erstellt_von uuid NOT NULL REFERENCES nutzer (id)
        );

        CREATE TABLE mitgliedschaft (
            nutzer_id   uuid NOT NULL REFERENCES nutzer (id),
            sammlung_id uuid NOT NULL REFERENCES sammlung (id) ON DELETE CASCADE,
            PRIMARY KEY (nutzer_id, sammlung_id)
        );
        -- Der PK-Index beginnt mit nutzer_id; für "wer ist Mitglied in
        -- Sammlung X?" (Policies) braucht es einen Index auf sammlung_id.
        CREATE INDEX mitgliedschaft_sammlung_idx ON mitgliedschaft (sammlung_id);

        -- Ein Eintrag ist ein Element des LWW-element-Sets je Sammlung.
        -- erfasst_*: erste Erfassung (Minimum), zuletzt_erfasst_*: letzte (Maximum).
        CREATE TABLE eintrag (
            sammlung_id         uuid NOT NULL REFERENCES sammlung (id) ON DELETE CASCADE,
            kennzeichen         text NOT NULL
                                CHECK (kennzeichen ~ '^[A-ZÄÖÜ]{1,3} [A-Z]{1,2} [1-9][0-9]{0,3}[EH]?$'),
            erfasst_am          timestamptz NOT NULL,
            erfasst_von         uuid NOT NULL REFERENCES nutzer (id),
            zuletzt_erfasst_am  timestamptz NOT NULL,
            zuletzt_erfasst_von uuid NOT NULL REFERENCES nutzer (id),
            geloescht_am        timestamptz,
            geaendert_am        timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (sammlung_id, kennzeichen),
            CHECK (zuletzt_erfasst_am >= erfasst_am)
        );
        -- Für den Pull "alle Änderungen seit Stand X".
        CREATE INDEX eintrag_geaendert_idx ON eintrag (geaendert_am);
        """
    )


def downgrade() -> None:
    # Umgekehrte Reihenfolge wegen der Fremdschlüssel.
    op.execute(
        """
        DROP TABLE eintrag;
        DROP TABLE mitgliedschaft;
        DROP TABLE sammlung;
        DROP TABLE nutzer;
        """
    )
