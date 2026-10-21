"""Zugriffstrennung: eingeschränkte Rolle app_user und Row-Level-Security.

Die API verbindet sich ab jetzt als app_user. Diese Rolle
- ist kein Superuser und hat kein BYPASSRLS, kann RLS also nicht umgehen,
- hat nur die Rechte, die die API braucht (Least Privilege),
- sieht ohne gesetzten Nutzerkontext (app.nutzer_id) keine einzige Zeile.

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-21
"""

import os
from typing import Sequence, Union

from alembic import op

revision: str = "0003"
down_revision: Union[str, Sequence[str], None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABELLEN = ["nutzer", "sammlung", "mitgliedschaft", "eintrag", "zugang"]

POLICIES = [
    ("nutzer_lesen", "nutzer"),
    ("sammlung_lesen", "sammlung"),
    ("sammlung_anlegen", "sammlung"),
    ("sammlung_loeschen", "sammlung"),
    ("mitgliedschaft_lesen", "mitgliedschaft"),
    ("mitgliedschaft_aufnehmen", "mitgliedschaft"),
    ("mitgliedschaft_beenden", "mitgliedschaft"),
    ("eintrag_lesen", "eintrag"),
    ("eintrag_erfassen", "eintrag"),
    ("eintrag_aendern", "eintrag"),
]

DEFINER_FUNKTIONEN = [
    "ist_mitglied(uuid)",
    "ist_ersteller(uuid)",
    "teilt_sammlung_mit(uuid)",
    "nutzer_registrieren(text, bytea)",
    "nutzer_zu_token(bytea)",
]


def upgrade() -> None:
    # --- 1. Rolle --------------------------------------------------------------
    # Rollen gelten für den ganzen Postgres-Server, nicht nur für eine Datenbank.
    # Deshalb "nur anlegen, wenn es sie noch nicht gibt" (die Test-DB läuft auf
    # demselben Server). Das Passwort kommt aus der .env.
    passwort = os.environ.get("APP_DB_PASSWORD", "app").replace("'", "''")
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'app_user') THEN
                CREATE ROLE app_user;
            END IF;
        END
        $$;
        """
    )
    op.execute(
        f"ALTER ROLE app_user WITH LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD '{passwort}';"
    )

    # --- 2. Hilfsfunktionen ----------------------------------------------------
    op.execute(
        """
        -- Wer stellt die Anfrage? Wird von der API je Transaktion gesetzt.
        -- Nicht gesetzt -> NULL -> jede Policy ergibt "nein" (fail-closed).
        -- nullif, weil die Einstellung nach Transaktionsende '' statt NULL ist.
        CREATE FUNCTION app_nutzer() RETURNS uuid
            LANGUAGE sql STABLE
            AS $$ SELECT nullif(current_setting('app.nutzer_id', true), '')::uuid $$;

        -- SECURITY DEFINER: läuft mit den Rechten des Eigentümers, also ohne RLS.
        -- Nötig, weil z. B. die Policy auf mitgliedschaft selbst in mitgliedschaft
        -- nachsehen muss; ohne DEFINER würde sie sich endlos selbst aufrufen.
        -- SET search_path verhindert, dass jemand Tabellen gleichen Namens
        -- unterschiebt.
        CREATE FUNCTION ist_mitglied(p_sammlung uuid) RETURNS boolean
            LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public
            AS $$
                SELECT EXISTS (
                    SELECT 1 FROM mitgliedschaft
                    WHERE sammlung_id = p_sammlung AND nutzer_id = app_nutzer()
                )
            $$;

        CREATE FUNCTION ist_ersteller(p_sammlung uuid) RETURNS boolean
            LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public
            AS $$
                SELECT EXISTS (
                    SELECT 1 FROM sammlung
                    WHERE id = p_sammlung AND erstellt_von = app_nutzer()
                )
            $$;

        -- Anzeigenamen sind nur für Mitglieder gemeinsamer Sammlungen sichtbar.
        CREATE FUNCTION teilt_sammlung_mit(p_nutzer uuid) RETURNS boolean
            LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public
            AS $$
                SELECT EXISTS (
                    SELECT 1
                    FROM mitgliedschaft ich
                    JOIN mitgliedschaft andere ON andere.sammlung_id = ich.sammlung_id
                    WHERE ich.nutzer_id = app_nutzer() AND andere.nutzer_id = p_nutzer
                )
            $$;

        -- Registrierung: Es gibt noch keinen Nutzerkontext, und app_user darf
        -- weder in nutzer noch in zugang direkt schreiben. Diese eine Funktion
        -- darf genau das: einen Nutzer mit Token-Hash anlegen.
        CREATE FUNCTION nutzer_registrieren(p_anzeigename text, p_token_hash bytea)
            RETURNS uuid
            LANGUAGE plpgsql SECURITY DEFINER SET search_path = public
            AS $$
            DECLARE
                neue_id uuid;
            BEGIN
                INSERT INTO nutzer (anzeigename) VALUES (p_anzeigename)
                    RETURNING id INTO neue_id;
                INSERT INTO zugang (token_hash, nutzer_id) VALUES (p_token_hash, neue_id);
                RETURN neue_id;
            END
            $$;

        -- Anmeldung: zu einem Token-Hash genau eine Nutzer-ID liefern, sonst NULL.
        -- app_user kann die Tabelle zugang selbst nicht lesen.
        CREATE FUNCTION nutzer_zu_token(p_token_hash bytea) RETURNS uuid
            LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public
            AS $$ SELECT nutzer_id FROM zugang WHERE token_hash = p_token_hash $$;
        """
    )
    # Funktionen darf standardmäßig jeder aufrufen (PUBLIC). Für die
    # DEFINER-Funktionen nur app_user.
    funktionen = ", ".join(DEFINER_FUNKTIONEN)
    op.execute(f"REVOKE ALL ON FUNCTION {funktionen} FROM PUBLIC;")
    op.execute(f"GRANT EXECUTE ON FUNCTION {funktionen} TO app_user;")

    # --- 3. Rechte auf Tabellen (Least Privilege) ------------------------------
    op.execute(
        """
        GRANT USAGE ON SCHEMA public TO app_user;
        GRANT SELECT                 ON nutzer         TO app_user;
        GRANT SELECT, INSERT, DELETE ON sammlung       TO app_user;
        GRANT SELECT, INSERT, DELETE ON mitgliedschaft TO app_user;
        GRANT SELECT, INSERT, UPDATE ON eintrag        TO app_user;
        -- zugang: keine Rechte, nur über die Funktionen oben.
        """
    )

    # --- 4. Row-Level-Security einschalten -------------------------------------
    # FORCE: RLS gilt auch für den Eigentümer der Tabelle, falls der kein
    # Superuser ist. Ein Superuser umgeht RLS immer; deshalb verbindet sich die
    # API eben nicht als postgres.
    for tabelle in TABELLEN:
        op.execute(f"ALTER TABLE {tabelle} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {tabelle} FORCE ROW LEVEL SECURITY;")

    # --- 5. Policies -----------------------------------------------------------
    # USING: welche bestehenden Zeilen man sieht bzw. löschen/ändern darf.
    # WITH CHECK: welche neuen Zeilen man schreiben darf.
    # Für Tabellen/Aktionen ohne Policy gilt: verboten.
    op.execute(
        """
        CREATE POLICY nutzer_lesen ON nutzer
            FOR SELECT TO app_user
            USING (id = app_nutzer() OR teilt_sammlung_mit(id));

        -- erstellt_von = app_nutzer(): Im Moment des Anlegens ist der Ersteller
        -- noch kein Mitglied, muss die neue Zeile aber sehen (RETURNING).
        CREATE POLICY sammlung_lesen ON sammlung
            FOR SELECT TO app_user
            USING (ist_mitglied(id) OR erstellt_von = app_nutzer());

        CREATE POLICY sammlung_anlegen ON sammlung
            FOR INSERT TO app_user
            WITH CHECK (erstellt_von = app_nutzer());

        CREATE POLICY sammlung_loeschen ON sammlung
            FOR DELETE TO app_user
            USING (erstellt_von = app_nutzer());

        CREATE POLICY mitgliedschaft_lesen ON mitgliedschaft
            FOR SELECT TO app_user
            USING (ist_mitglied(sammlung_id));

        -- Mitglieder nehmen auf (FA-04); der Ersteller trägt sich beim Anlegen
        -- selbst als erstes Mitglied ein.
        CREATE POLICY mitgliedschaft_aufnehmen ON mitgliedschaft
            FOR INSERT TO app_user
            WITH CHECK (ist_mitglied(sammlung_id) OR ist_ersteller(sammlung_id));

        -- Austritt: eigene Mitgliedschaft, aber nicht als Ersteller.
        -- Entfernen: fremde Mitgliedschaft, nur als Ersteller.
        CREATE POLICY mitgliedschaft_beenden ON mitgliedschaft
            FOR DELETE TO app_user
            USING (
                (nutzer_id = app_nutzer() AND NOT ist_ersteller(sammlung_id))
                OR (nutzer_id <> app_nutzer() AND ist_ersteller(sammlung_id))
            );

        -- Einträge: werden in Woche 6 genauer ausgearbeitet. Gelöscht wird nur
        -- logisch (geloescht_am setzen = UPDATE), daher keine DELETE-Policy.
        CREATE POLICY eintrag_lesen ON eintrag
            FOR SELECT TO app_user
            USING (ist_mitglied(sammlung_id));

        CREATE POLICY eintrag_erfassen ON eintrag
            FOR INSERT TO app_user
            WITH CHECK (ist_mitglied(sammlung_id));

        CREATE POLICY eintrag_aendern ON eintrag
            FOR UPDATE TO app_user
            USING (ist_mitglied(sammlung_id))
            WITH CHECK (ist_mitglied(sammlung_id));

        -- zugang: absichtlich keine Policy.
        """
    )


def downgrade() -> None:
    for name, tabelle in POLICIES:
        op.execute(f"DROP POLICY {name} ON {tabelle};")
    for tabelle in TABELLEN:
        op.execute(f"ALTER TABLE {tabelle} NO FORCE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {tabelle} DISABLE ROW LEVEL SECURITY;")
    op.execute(
        """
        REVOKE ALL ON ALL TABLES IN SCHEMA public FROM app_user;
        REVOKE USAGE ON SCHEMA public FROM app_user;
        """
    )
    op.execute(f"DROP FUNCTION {', '.join(DEFINER_FUNKTIONEN)};")
    op.execute("DROP FUNCTION app_nutzer();")
    # Die Rolle app_user bleibt bestehen: Sie gilt serverweit und kann noch in
    # anderen Datenbanken (z. B. der Test-DB) Rechte haben.
