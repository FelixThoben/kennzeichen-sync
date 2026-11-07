"""Erfassungen mit eigener Kennung statt Vergleich von Zeitstempeln (OR-Set).

Bisher entschied der Zeitpunkt, ob eine Löschung oder eine Erfassung gewinnt.
Geht die Uhr eines Geräts falsch, kann das zum falschen Ergebnis führen. Ab jetzt
besteht ein Eintrag aus einer Menge von Erfassungen, jede mit einer Kennung, die
das Gerät vergibt (Observed-Remove-Set):

- Erfassen fügt eine Erfassung mit neuer Kennung hinzu. Je Nutzer und Eintrag
  gilt höchstens eine Erfassung; mehrere Nutzer können dasselbe Kennzeichen
  erfassen (wer hat es alles gesehen).
- Löschen entfernt genau die Erfassungen, deren Kennungen das löschende Gerät
  kannte. Erfassungen, die es nicht kannte, bleiben bestehen.
- Sichtbar ist ein Eintrag, solange mindestens eine Erfassung nicht entfernt ist.
- Angezeigt wird die früheste nicht entfernte Erfassung (FA-11). Die Uhrzeit
  dient also nur noch der Anzeige.

Erfassungen kommen nur hinzu und werden höchstens einmal entfernt, nie wieder
hergestellt. Das Ergebnis hängt deshalb nicht von der Reihenfolge ab (NFA-08),
und doppelt geschickte Operationen ändern nichts (K6).

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-07
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0007"
down_revision: Union[str, Sequence[str], None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # --- A. Neue Tabelle erfassung --------------------------------------------
    # Die Kennung vergibt das Gerät (wie bei Sammlungen), damit es offline
    # erfassen und später genau diese Erfassung löschen kann.
    # entfernt_am: leer, solange die Erfassung gilt. Gesetzt wird es mit der Uhr
    # des Servers und dient nur dem Aufräumen nach 30 Tagen.
    op.execute(
        """
        CREATE TABLE erfassung (
            id           uuid PRIMARY KEY,
            sammlung_id  uuid NOT NULL,
            kennzeichen  text NOT NULL,
            erfasst_am   timestamptz NOT NULL,
            erfasst_von  uuid NOT NULL REFERENCES nutzer (id),
            entfernt_am  timestamptz,
            FOREIGN KEY (sammlung_id, kennzeichen)
                REFERENCES eintrag (sammlung_id, kennzeichen) ON DELETE CASCADE
        );
        CREATE INDEX erfassung_eintrag_idx ON erfassung (sammlung_id, kennzeichen);

        -- Je Nutzer und Eintrag höchstens eine gültige Erfassung. Entfernte zählen
        -- nicht mit: Nach einer Löschung darf derselbe Nutzer erneut erfassen.
        CREATE UNIQUE INDEX erfassung_einmal_je_nutzer
            ON erfassung (sammlung_id, kennzeichen, erfasst_von)
            WHERE entfernt_am IS NULL;
        """
    )

    # --- B. Bestehende Einträge übernehmen --------------------------------------
    # Jeder sichtbare Eintrag wird zu genau einer Erfassung, nämlich der bisher
    # angezeigten. Unsichtbare Einträge (reine Löschmarker) fallen weg.
    op.execute(
        """
        INSERT INTO erfassung (id, sammlung_id, kennzeichen, erfasst_am, erfasst_von)
        SELECT gen_random_uuid(), sammlung_id, kennzeichen,
               CASE WHEN geloescht_am IS NULL OR erfasst_am > geloescht_am
                    THEN erfasst_am ELSE zuletzt_erfasst_am END,
               CASE WHEN geloescht_am IS NULL OR erfasst_am > geloescht_am
                    THEN erfasst_von ELSE zuletzt_erfasst_von END
        FROM eintrag
        WHERE zuletzt_erfasst_am IS NOT NULL
          AND (geloescht_am IS NULL OR zuletzt_erfasst_am >= geloescht_am);

        DELETE FROM eintrag e
        WHERE NOT EXISTS (
            SELECT 1 FROM erfassung f
            WHERE f.sammlung_id = e.sammlung_id AND f.kennzeichen = e.kennzeichen
        );
        """
    )

    # --- C. Alte Spalten und Funktionen entfernen -------------------------------
    # Der Eintrag behält nur seinen Schlüssel und geaendert_am (Stand X für den Pull).
    # Prüfbedingungen, die sich auf die entfernten Spalten beziehen, entfallen mit.
    op.execute(
        """
        DROP FUNCTION eintrag_anwenden(uuid, text, text, timestamptz);
        DROP TRIGGER eintrag_pruefen ON eintrag;
        DROP FUNCTION eintrag_pruefen();
        ALTER TABLE eintrag
            DROP CONSTRAINT eintrag_nicht_leer,
            DROP CONSTRAINT eintrag_erfassung_vollstaendig,
            DROP COLUMN erfasst_am,
            DROP COLUMN erfasst_von,
            DROP COLUMN zuletzt_erfasst_am,
            DROP COLUMN zuletzt_erfasst_von,
            DROP COLUMN geloescht_am;
        """
    )

    # --- D. Wächter für eintrag ------------------------------------------------
    # Wie bisher: Das Kennzeichen muss zum Kriterium der Sammlung passen, ohne das
    # Kennzeichen in der Meldung zu nennen (NFA-06). geaendert_am setzt immer der
    # Server. Geändert wird ein Eintrag nur noch, wenn sich eine seiner
    # Erfassungen ändert (Trigger in F).
    op.execute(
        """
        CREATE FUNCTION eintrag_pruefen() RETURNS trigger
            LANGUAGE plpgsql
            AS $$
            DECLARE
                v_kriterium text;
            BEGIN
                -- Ist die Sammlung für den Nutzer unsichtbar (kein Mitglied), ist
                -- v_kriterium NULL und RLS lehnt anschließend ab.
                SELECT kriterium INTO v_kriterium FROM sammlung WHERE id = NEW.sammlung_id;
                IF v_kriterium IS NOT NULL
                   AND split_part(NEW.kennzeichen, ' ', 2) <> v_kriterium THEN
                    RAISE EXCEPTION 'Kennzeichen passt nicht zum Kriterium der Sammlung'
                        USING ERRCODE = 'check_violation';
                END IF;

                NEW.geaendert_am := now();
                RETURN NEW;
            END
            $$;

        CREATE TRIGGER eintrag_pruefen
            BEFORE INSERT OR UPDATE ON eintrag
            FOR EACH ROW EXECUTE FUNCTION eintrag_pruefen();
        """
    )

    # --- E. Wächter für erfassung ----------------------------------------------
    # Läuft bei JEDEM Schreiben, egal ob über die Funktionen unten oder per SQL.
    op.execute(
        """
        CREATE FUNCTION erfassung_pruefen() RETURNS trigger
            LANGUAGE plpgsql
            AS $$
            DECLARE
                v_nutzer uuid := app_nutzer();
            BEGIN
                IF TG_OP = 'INSERT' THEN
                    -- 1. Niemand erfasst im Namen eines anderen. Ohne Nutzerkontext
                    --    (Administration) entfällt die Prüfung; für app_user greift
                    --    dann ohnehin RLS.
                    IF v_nutzer IS NOT NULL AND NEW.erfasst_von <> v_nutzer THEN
                        RAISE EXCEPTION 'Erfassung nur im eigenen Namen möglich'
                            USING ERRCODE = 'insufficient_privilege';
                    END IF;
                    -- 2. Zeitpunkte aus der Zukunft auf die Serverzeit kappen (K11).
                    IF NEW.erfasst_am > now() THEN
                        NEW.erfasst_am := now();
                    END IF;
                    -- 3. Eine neue Erfassung gilt immer.
                    NEW.entfernt_am := NULL;
                ELSE
                    -- 4. Eine Erfassung lässt sich nicht verändern, nur entfernen.
                    IF NEW.id IS DISTINCT FROM OLD.id
                       OR NEW.sammlung_id IS DISTINCT FROM OLD.sammlung_id
                       OR NEW.kennzeichen IS DISTINCT FROM OLD.kennzeichen
                       OR NEW.erfasst_am IS DISTINCT FROM OLD.erfasst_am
                       OR NEW.erfasst_von IS DISTINCT FROM OLD.erfasst_von THEN
                        RAISE EXCEPTION 'Eine Erfassung kann nicht verändert, nur entfernt werden'
                            USING ERRCODE = 'check_violation';
                    END IF;
                    -- 5. Entfernt bleibt entfernt, mit dem ersten Zeitpunkt. Sonst
                    --    setzt der Server den Zeitpunkt mit seiner eigenen Uhr.
                    IF OLD.entfernt_am IS NOT NULL THEN
                        NEW.entfernt_am := OLD.entfernt_am;
                    ELSIF NEW.entfernt_am IS NOT NULL THEN
                        NEW.entfernt_am := now();
                    END IF;
                END IF;
                RETURN NEW;
            END
            $$;

        CREATE TRIGGER erfassung_pruefen
            BEFORE INSERT OR UPDATE ON erfassung
            FOR EACH ROW EXECUTE FUNCTION erfassung_pruefen();
        """
    )

    # --- F. Änderung an den Eintrag melden ---------------------------------------
    # Kommt eine Erfassung hinzu oder wird eine entfernt, ist der Eintrag geändert
    # und muss beim nächsten Pull mitgeliefert werden. Eine doppelt geschickte
    # Operation ändert keine Erfassung und damit auch geaendert_am nicht (K6).
    op.execute(
        """
        CREATE FUNCTION erfassung_meldet_aenderung() RETURNS trigger
            LANGUAGE plpgsql
            AS $$
            BEGIN
                IF TG_OP = 'INSERT' OR NEW.entfernt_am IS DISTINCT FROM OLD.entfernt_am THEN
                    UPDATE eintrag SET geaendert_am = now()
                    WHERE sammlung_id = NEW.sammlung_id AND kennzeichen = NEW.kennzeichen;
                END IF;
                RETURN NULL;
            END
            $$;

        CREATE TRIGGER erfassung_meldet_aenderung
            AFTER INSERT OR UPDATE ON erfassung
            FOR EACH ROW EXECUTE FUNCTION erfassung_meldet_aenderung();
        """
    )

    # --- G. Rechte und Row-Level-Security ----------------------------------------
    # Wie bei eintrag: nur Mitglieder. Kein DELETE, entfernt wird nur logisch.
    op.execute(
        """
        GRANT SELECT, INSERT, UPDATE ON erfassung TO app_user;
        ALTER TABLE erfassung ENABLE ROW LEVEL SECURITY;
        ALTER TABLE erfassung FORCE ROW LEVEL SECURITY;

        CREATE POLICY erfassung_lesen ON erfassung
            FOR SELECT TO app_user
            USING (ist_mitglied(sammlung_id));

        CREATE POLICY erfassung_hinzufuegen ON erfassung
            FOR INSERT TO app_user
            WITH CHECK (ist_mitglied(sammlung_id));

        CREATE POLICY erfassung_entfernen ON erfassung
            FOR UPDATE TO app_user
            USING (ist_mitglied(sammlung_id))
            WITH CHECK (ist_mitglied(sammlung_id));
        """
    )

    # --- H. Operationen ---------------------------------------------------------
    # Laufen mit den Rechten des Aufrufers (kein SECURITY DEFINER): RLS und die
    # Wächter greifen also auch hier.
    op.execute(
        """
        CREATE FUNCTION erfassung_hinzufuegen(
            p_id          uuid,
            p_sammlung    uuid,
            p_kennzeichen text,
            p_zeitpunkt   timestamptz
        ) RETURNS void
            LANGUAGE plpgsql
            AS $$
            DECLARE
                v_nutzer uuid := app_nutzer();
            BEGIN
                IF v_nutzer IS NULL THEN
                    RAISE EXCEPTION 'Kein Nutzerkontext gesetzt'
                        USING ERRCODE = 'insufficient_privilege';
                END IF;

                -- Den Eintrag gibt es beim ersten Erfassen noch nicht.
                INSERT INTO eintrag (sammlung_id, kennzeichen)
                VALUES (p_sammlung, p_kennzeichen)
                ON CONFLICT DO NOTHING;

                -- Hat der Nutzer das Kennzeichen hier schon gültig erfasst (etwa
                -- offline auf einem zweiten Gerät), scheitert das am Index
                -- erfassung_einmal_je_nutzer; der Sync meldet "schon_erfasst".
                INSERT INTO erfassung (id, sammlung_id, kennzeichen, erfasst_am, erfasst_von)
                VALUES (p_id, p_sammlung, p_kennzeichen, p_zeitpunkt, v_nutzer)
                ON CONFLICT (id) DO NOTHING;

                IF NOT FOUND THEN
                    -- Die Kennung gibt es schon. Ist es dieselbe Erfassung (erneut
                    -- geschickt), ist nichts zu tun. Sonst ist die Kennung vergeben.
                    PERFORM 1 FROM erfassung
                    WHERE id = p_id AND sammlung_id = p_sammlung
                      AND kennzeichen = p_kennzeichen AND erfasst_von = v_nutzer;
                    IF NOT FOUND THEN
                        RAISE EXCEPTION 'Kennung der Erfassung bereits vergeben'
                            USING ERRCODE = 'unique_violation';
                    END IF;
                END IF;
            END
            $$;

        -- Entfernt nur die genannten Erfassungen. Kennungen, die es nicht (mehr)
        -- gibt oder die schon entfernt sind, werden übergangen.
        CREATE FUNCTION erfassungen_entfernen(
            p_sammlung    uuid,
            p_kennzeichen text,
            p_ids         uuid[]
        ) RETURNS void
            LANGUAGE plpgsql
            AS $$
            BEGIN
                IF app_nutzer() IS NULL THEN
                    RAISE EXCEPTION 'Kein Nutzerkontext gesetzt'
                        USING ERRCODE = 'insufficient_privilege';
                END IF;
                -- Ohne diese Prüfung fände RLS einfach keine Zeilen, und die
                -- Operation sähe erfolgreich aus. Gleiche Meldung für fremde und
                -- nicht vorhandene Sammlungen (FA-03).
                IF NOT ist_mitglied(p_sammlung) THEN
                    RAISE EXCEPTION 'Kein Zugriff auf diese Sammlung'
                        USING ERRCODE = 'insufficient_privilege';
                END IF;

                UPDATE erfassung SET entfernt_am = now()
                WHERE sammlung_id = p_sammlung
                  AND kennzeichen = p_kennzeichen
                  AND id = ANY (p_ids)
                  AND entfernt_am IS NULL;
            END
            $$;

        REVOKE ALL ON FUNCTION erfassung_hinzufuegen(uuid, uuid, text, timestamptz) FROM PUBLIC;
        REVOKE ALL ON FUNCTION erfassungen_entfernen(uuid, text, uuid[]) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION erfassung_hinzufuegen(uuid, uuid, text, timestamptz) TO app_user;
        GRANT EXECUTE ON FUNCTION erfassungen_entfernen(uuid, text, uuid[]) TO app_user;
        """
    )

    # --- I. Aufräumen nach 30 Tagen ---------------------------------------------
    # Entfernte Erfassungen werden nach Ablauf der Frist endgültig gelöscht,
    # danach Einträge, die keine Erfassung mehr haben. Maßstab ist entfernt_am,
    # also die Uhr des Servers. Rechte bleiben beim Ersetzen erhalten (nur der
    # Betreiber darf aufrufen).
    op.execute(
        """
        CREATE OR REPLACE FUNCTION loeschmarker_aufraeumen(p_frist interval DEFAULT interval '30 days')
            RETURNS integer
            LANGUAGE plpgsql
            AS $$
            DECLARE
                v_grenze timestamptz := now() - p_frist;
                v_anzahl integer;
            BEGIN
                UPDATE loeschgrenze SET grenze = GREATEST(grenze, v_grenze) WHERE id = 1;

                DELETE FROM erfassung WHERE entfernt_am < v_grenze;
                GET DIAGNOSTICS v_anzahl = ROW_COUNT;

                DELETE FROM eintrag e
                WHERE NOT EXISTS (
                    SELECT 1 FROM erfassung f
                    WHERE f.sammlung_id = e.sammlung_id AND f.kennzeichen = e.kennzeichen
                );
                RETURN v_anzahl;
            END
            $$;
        """
    )


def downgrade() -> None:
    # Zurück zu erster/letzter Erfassung und Löschmarker. Dabei gehen Erfassungen
    # zwischen der ersten und der letzten verloren; mehr konnte das alte Schema
    # nicht speichern.
    op.execute(
        """
        DROP FUNCTION erfassungen_entfernen(uuid, text, uuid[]);
        DROP FUNCTION erfassung_hinzufuegen(uuid, uuid, text, timestamptz);
        DROP TRIGGER eintrag_pruefen ON eintrag;
        DROP FUNCTION eintrag_pruefen();

        ALTER TABLE eintrag
            ADD COLUMN erfasst_am          timestamptz,
            ADD COLUMN erfasst_von         uuid REFERENCES nutzer (id),
            ADD COLUMN zuletzt_erfasst_am  timestamptz,
            ADD COLUMN zuletzt_erfasst_von uuid REFERENCES nutzer (id),
            ADD COLUMN geloescht_am        timestamptz,
            ADD CHECK (zuletzt_erfasst_am >= erfasst_am);

        UPDATE eintrag e SET
            erfasst_am          = g.erste_am,
            erfasst_von         = g.erste_von,
            zuletzt_erfasst_am  = g.letzte_am,
            zuletzt_erfasst_von = g.letzte_von
        FROM (
            SELECT sammlung_id, kennzeichen,
                   (array_agg(erfasst_am  ORDER BY erfasst_am, erfasst_von))[1]           AS erste_am,
                   (array_agg(erfasst_von ORDER BY erfasst_am, erfasst_von))[1]           AS erste_von,
                   (array_agg(erfasst_am  ORDER BY erfasst_am DESC, erfasst_von DESC))[1] AS letzte_am,
                   (array_agg(erfasst_von ORDER BY erfasst_am DESC, erfasst_von DESC))[1] AS letzte_von
            FROM erfassung WHERE entfernt_am IS NULL
            GROUP BY sammlung_id, kennzeichen
        ) g
        WHERE e.sammlung_id = g.sammlung_id AND e.kennzeichen = g.kennzeichen;

        DELETE FROM eintrag WHERE erfasst_am IS NULL;  -- nur entfernte Erfassungen
        DROP TABLE erfassung;
        DROP FUNCTION erfassung_meldet_aenderung();
        DROP FUNCTION erfassung_pruefen();

        CREATE OR REPLACE FUNCTION loeschmarker_aufraeumen(p_frist interval DEFAULT interval '30 days')
            RETURNS integer
            LANGUAGE plpgsql
            AS $$
            DECLARE
                v_grenze timestamptz := now() - p_frist;
                v_anzahl integer;
            BEGIN
                UPDATE loeschgrenze SET grenze = GREATEST(grenze, v_grenze) WHERE id = 1;
                DELETE FROM eintrag
                WHERE geloescht_am < v_grenze
                  AND (zuletzt_erfasst_am IS NULL OR zuletzt_erfasst_am < geloescht_am);
                GET DIAGNOSTICS v_anzahl = ROW_COUNT;
                RETURN v_anzahl;
            END
            $$;
        """
    )
    # Wächter und eintrag_anwenden in der Fassung von 0004 wiederherstellen.
    import importlib.util
    from pathlib import Path

    pfad = Path(__file__).with_name("0004_eintraege.py")
    spec = importlib.util.spec_from_file_location("migration_0004", pfad)
    m0004 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m0004)
    m0004.upgrade()
