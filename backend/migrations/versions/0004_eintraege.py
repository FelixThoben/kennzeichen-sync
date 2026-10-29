"""Einträge: Prüfungen beim Schreiben und Zusammenführen von Operationen.

Setzt das Konfliktkonzept (LWW-element-Set) in der Datenbank um:
- erste Erfassung  = frühester Zeitpunkt   (FA-11)
- letzte Erfassung = spätester Zeitpunkt
- Löschmarker      = spätester Löschzeitpunkt (FA-12)
Sichtbar ist ein Eintrag, wenn die letzte Erfassung nicht vor der letzten
Löschung liegt. Weil nur Minimum und Maximum gebildet werden, ist das Ergebnis
unabhängig von der Reihenfolge der Operationen (NFA-08).

Revision ID: 0004
Revises: 0003
Create Date: 2026-10-29
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0004"
down_revision: Union[str, Sequence[str], None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # --- A. Einträge ohne Erfassung erlauben ----------------------------------
    # Damit die Reihenfolge wirklich keine Rolle spielt, darf eine Löschung auch
    # ankommen, bevor der Server die zugehörige Erfassung kennt. Der Eintrag
    # besteht dann vorerst nur aus dem Löschmarker.
    op.execute(
        """
        ALTER TABLE eintrag
            ALTER COLUMN erfasst_am          DROP NOT NULL,
            ALTER COLUMN erfasst_von         DROP NOT NULL,
            ALTER COLUMN zuletzt_erfasst_am  DROP NOT NULL,
            ALTER COLUMN zuletzt_erfasst_von DROP NOT NULL;

        -- Erste und letzte Erfassung sind entweder vollständig oder gar nicht da.
        ALTER TABLE eintrag ADD CONSTRAINT eintrag_erfassung_vollstaendig CHECK (
                (erfasst_am IS NULL) = (erfasst_von IS NULL)
            AND (erfasst_am IS NULL) = (zuletzt_erfasst_am IS NULL)
            AND (erfasst_am IS NULL) = (zuletzt_erfasst_von IS NULL)
        );

        -- Ein Eintrag ohne Erfassung und ohne Löschmarker ergibt keinen Sinn.
        ALTER TABLE eintrag ADD CONSTRAINT eintrag_nicht_leer CHECK (
            erfasst_am IS NOT NULL OR geloescht_am IS NOT NULL
        );
        """
    )

    # --- B. Wächter: läuft bei JEDEM Schreiben auf eintrag ---------------------
    # Egal ob über die API, den Sync oder direkt per SQL.
    op.execute(
        """
        CREATE FUNCTION eintrag_pruefen() RETURNS trigger
            LANGUAGE plpgsql
            AS $$
            DECLARE
                v_kriterium text;
                v_nutzer    uuid := app_nutzer();
                v_jetzt     timestamptz := now();
                v_vorher    timestamptz;
            BEGIN
                -- 1. Das Kennzeichen muss zum Kriterium der Sammlung passen.
                --    Ist die Sammlung für den Nutzer unsichtbar (kein Mitglied), ist
                --    v_kriterium NULL und RLS lehnt anschließend ab, mit derselben
                --    Meldung wie bisher. Die Meldung nennt das Kennzeichen bewusst
                --    nicht (NFA-06: keine Kennzeichen in Fehlermeldungen).
                SELECT kriterium INTO v_kriterium FROM sammlung WHERE id = NEW.sammlung_id;
                IF v_kriterium IS NOT NULL
                   AND split_part(NEW.kennzeichen, ' ', 2) <> v_kriterium THEN
                    RAISE EXCEPTION 'Kennzeichen passt nicht zum Kriterium der Sammlung'
                        USING ERRCODE = 'check_violation';
                END IF;

                -- 2. Niemand erfasst im Namen eines anderen. Neu eingetragene
                --    Urheber müssen der angemeldete Nutzer sein; bestehende Werte
                --    anderer Mitglieder dürfen erhalten bleiben. Ohne Nutzerkontext
                --    (Administration) entfällt die Prüfung; für app_user greift
                --    dann ohnehin RLS.
                IF v_nutzer IS NOT NULL THEN
                    IF TG_OP = 'INSERT' THEN
                        IF NEW.erfasst_von <> v_nutzer OR NEW.zuletzt_erfasst_von <> v_nutzer THEN
                            RAISE EXCEPTION 'Erfassung nur im eigenen Namen möglich'
                                USING ERRCODE = 'insufficient_privilege';
                        END IF;
                    ELSE
                        IF (NEW.erfasst_von IS DISTINCT FROM OLD.erfasst_von
                                AND NEW.erfasst_von IS DISTINCT FROM v_nutzer)
                           OR (NEW.zuletzt_erfasst_von IS DISTINCT FROM OLD.zuletzt_erfasst_von
                                AND NEW.zuletzt_erfasst_von IS DISTINCT FROM v_nutzer) THEN
                            RAISE EXCEPTION 'Erfassung nur im eigenen Namen möglich'
                                USING ERRCODE = 'insufficient_privilege';
                        END IF;
                    END IF;
                END IF;

                -- 3. Zeitstempel aus der Zukunft auf die Serverzeit kappen (K11).
                IF NEW.erfasst_am > v_jetzt THEN NEW.erfasst_am := v_jetzt; END IF;
                IF NEW.zuletzt_erfasst_am > v_jetzt THEN NEW.zuletzt_erfasst_am := v_jetzt; END IF;
                IF NEW.geloescht_am > v_jetzt THEN NEW.geloescht_am := v_jetzt; END IF;

                -- 4. geaendert_am setzt immer der Server ("Stand X" für den Pull),
                --    und nur, wenn sich wirklich etwas geändert hat. Eine doppelt
                --    geschickte Operation (K6) ändert damit gar nichts.
                IF TG_OP = 'UPDATE' THEN
                    v_vorher := OLD.geaendert_am;
                    NEW.geaendert_am := v_vorher;
                    IF NEW IS DISTINCT FROM OLD THEN
                        NEW.geaendert_am := v_jetzt;
                    END IF;
                ELSE
                    NEW.geaendert_am := v_jetzt;
                END IF;

                RETURN NEW;
            END
            $$;

        CREATE TRIGGER eintrag_pruefen
            BEFORE INSERT OR UPDATE ON eintrag
            FOR EACH ROW EXECUTE FUNCTION eintrag_pruefen();
        """
    )

    # --- C. Eine Operation anwenden ------------------------------------------
    # Läuft mit den Rechten des Aufrufers (kein SECURITY DEFINER): RLS und der
    # Wächter greifen also auch hier. Ein einziger Befehl je Operation, damit
    # sich gleichzeitige Anfragen nicht gegenseitig überschreiben.
    op.execute(
        """
        CREATE FUNCTION eintrag_anwenden(
            p_sammlung    uuid,
            p_kennzeichen text,
            p_art         text,
            p_zeitpunkt   timestamptz
        ) RETURNS void
            LANGUAGE plpgsql
            AS $$
            DECLARE
                v_nutzer uuid := app_nutzer();
                v_zeit   timestamptz := LEAST(p_zeitpunkt, now());
            BEGIN
                IF v_nutzer IS NULL THEN
                    RAISE EXCEPTION 'Kein Nutzerkontext gesetzt'
                        USING ERRCODE = 'insufficient_privilege';
                END IF;

                IF p_art = 'erfassen' THEN
                    -- Erste Erfassung: der frühere Zeitpunkt gewinnt, bei Gleichstand
                    -- die kleinere Nutzer-ID. Letzte Erfassung: der spätere Zeitpunkt,
                    -- bei Gleichstand die größere Nutzer-ID. So kommt auf jedem Weg
                    -- dasselbe heraus.
                    INSERT INTO eintrag AS e (sammlung_id, kennzeichen,
                                              erfasst_am, erfasst_von,
                                              zuletzt_erfasst_am, zuletzt_erfasst_von)
                    VALUES (p_sammlung, p_kennzeichen, v_zeit, v_nutzer, v_zeit, v_nutzer)
                    ON CONFLICT (sammlung_id, kennzeichen) DO UPDATE SET
                        erfasst_am = CASE
                            WHEN e.erfasst_am IS NULL
                              OR (EXCLUDED.erfasst_am, EXCLUDED.erfasst_von) < (e.erfasst_am, e.erfasst_von)
                            THEN EXCLUDED.erfasst_am ELSE e.erfasst_am END,
                        erfasst_von = CASE
                            WHEN e.erfasst_am IS NULL
                              OR (EXCLUDED.erfasst_am, EXCLUDED.erfasst_von) < (e.erfasst_am, e.erfasst_von)
                            THEN EXCLUDED.erfasst_von ELSE e.erfasst_von END,
                        zuletzt_erfasst_am = CASE
                            WHEN e.zuletzt_erfasst_am IS NULL
                              OR (EXCLUDED.zuletzt_erfasst_am, EXCLUDED.zuletzt_erfasst_von)
                               > (e.zuletzt_erfasst_am, e.zuletzt_erfasst_von)
                            THEN EXCLUDED.zuletzt_erfasst_am ELSE e.zuletzt_erfasst_am END,
                        zuletzt_erfasst_von = CASE
                            WHEN e.zuletzt_erfasst_am IS NULL
                              OR (EXCLUDED.zuletzt_erfasst_am, EXCLUDED.zuletzt_erfasst_von)
                               > (e.zuletzt_erfasst_am, e.zuletzt_erfasst_von)
                            THEN EXCLUDED.zuletzt_erfasst_von ELSE e.zuletzt_erfasst_von END;

                ELSIF p_art = 'loeschen' THEN
                    -- Löschmarker: der spätere Zeitpunkt gewinnt.
                    INSERT INTO eintrag AS e (sammlung_id, kennzeichen, geloescht_am)
                    VALUES (p_sammlung, p_kennzeichen, v_zeit)
                    ON CONFLICT (sammlung_id, kennzeichen) DO UPDATE SET
                        geloescht_am = GREATEST(e.geloescht_am, EXCLUDED.geloescht_am);

                ELSE
                    RAISE EXCEPTION 'Unbekannte Art der Operation'
                        USING ERRCODE = 'invalid_parameter_value';
                END IF;
            END
            $$;

        REVOKE ALL ON FUNCTION eintrag_anwenden(uuid, text, text, timestamptz) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION eintrag_anwenden(uuid, text, text, timestamptz) TO app_user;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP FUNCTION eintrag_anwenden(uuid, text, text, timestamptz);
        DROP TRIGGER eintrag_pruefen ON eintrag;
        DROP FUNCTION eintrag_pruefen();
        ALTER TABLE eintrag DROP CONSTRAINT eintrag_nicht_leer;
        ALTER TABLE eintrag DROP CONSTRAINT eintrag_erfassung_vollstaendig;
        -- Reine Löschmarker ohne Erfassung passen nicht ins alte Schema.
        DELETE FROM eintrag WHERE erfasst_am IS NULL;
        ALTER TABLE eintrag
            ALTER COLUMN erfasst_am          SET NOT NULL,
            ALTER COLUMN erfasst_von         SET NOT NULL,
            ALTER COLUMN zuletzt_erfasst_am  SET NOT NULL,
            ALTER COLUMN zuletzt_erfasst_von SET NOT NULL;
        """
    )
