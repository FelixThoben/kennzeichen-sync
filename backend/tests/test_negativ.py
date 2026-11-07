"""Negativtests: Angriffe direkt auf die Datenbank, an der API vorbei.

Annahme: Ein Angreifer kennt die Zugangsdaten der API (Rolle app_user) und kann
beliebiges SQL absetzen. Geprüft wird, dass die Datenbank die Trennung der
Sammlungen trotzdem allein erzwingt (NFA-04, FA-03).

Die Nummern N01 ... sind der Testkatalog für die Evaluation (Kapitel 6).

Ausgangslage (Fixture "welt"):
    Sammlung A: Ersteller Anna, Mitglieder Ben und Dora; Emil ist ausgetreten.
                Ein Eintrag von Anna.
    Sammlung C: Ersteller Clara, sonst niemand. Ein Eintrag von Clara.
    Clara hat mit Anna, Ben, Dora und Emil keine gemeinsame Sammlung.
"""

import uuid
from datetime import datetime, timezone

import psycopg
import pytest

RLS_VERLETZT = "row-level security"
KEIN_RECHT = "permission denied"


# --- Ausgangslage ----------------------------------------------------------------

@pytest.fixture
def welt(client, registriere, db):
    n = {name: registriere(name) for name in ["Anna", "Ben", "Clara", "Dora", "Emil"]}

    def sammlung(wer, kriterium):
        antwort = client.post(
            "/sammlungen",
            json={"kriterium": kriterium, "bezeichnung": f"{wer}s {kriterium}"},
            headers=n[wer]["header"],
        )
        return antwort.json()["id"]

    def einladen(wer, sammlung_id, wen):
        client.post(
            f"/sammlungen/{sammlung_id}/mitglieder",
            json={"nutzer_id": n[wen]["id"]},
            headers=n[wer]["header"],
        )

    a = sammlung("Anna", "AB")
    c = sammlung("Clara", "CD")
    for wen in ["Ben", "Dora", "Emil"]:
        einladen("Anna", a, wen)
    client.delete(f"/sammlungen/{a}/mitglieder/{n['Emil']['id']}", headers=n["Emil"]["header"])

    # Einträge direkt als postgres anlegen: Eintrag und eine Erfassung.
    jetzt = datetime.now(timezone.utc)
    erfassungen = {}
    for sammlung_id, wer, kennzeichen in [(a, "Anna", "D AB 1234"), (c, "Clara", "K CD 99")]:
        erfassungen[wer] = str(uuid.uuid4())
        db.execute("INSERT INTO eintrag (sammlung_id, kennzeichen) VALUES (%s, %s)", (sammlung_id, kennzeichen))
        db.execute(
            "INSERT INTO erfassung (id, sammlung_id, kennzeichen, erfasst_am, erfasst_von) VALUES (%s, %s, %s, %s, %s)",
            (erfassungen[wer], sammlung_id, kennzeichen, jetzt, n[wer]["id"]),
        )

    return {"A": a, "C": c, "erfassung_A": erfassungen["Anna"], **{name: n[name]["id"] for name in n}}


def als(conn, nutzer_id):
    """Setzt den Nutzerkontext für die laufende Transaktion, wie es die API tut."""
    conn.execute("SELECT set_config('app.nutzer_id', %s, true)", (str(nutzer_id),))


def anzahl(conn, sql, *parameter):
    return conn.execute(sql, parameter).fetchone()[0]


# --- Lesen ---------------------------------------------------------------------

def test_N01_fremde_sammlung_lesen(app_db, welt):
    als(app_db, welt["Clara"])

    assert anzahl(app_db, "SELECT count(*) FROM sammlung WHERE id = %s", welt["A"]) == 0
    assert anzahl(app_db, "SELECT count(*) FROM sammlung") == 1  # nur die eigene


def test_N02_fremde_eintraege_lesen(app_db, welt):
    als(app_db, welt["Clara"])

    kennzeichen = app_db.execute("SELECT kennzeichen FROM eintrag").fetchall()
    erfasst = app_db.execute("SELECT kennzeichen FROM erfassung").fetchall()

    assert kennzeichen == erfasst == [("K CD 99",)]


def test_N03_fremde_mitgliedschaften_lesen(app_db, welt):
    als(app_db, welt["Clara"])

    assert anzahl(app_db, "SELECT count(*) FROM mitgliedschaft WHERE sammlung_id = %s", welt["A"]) == 0


def test_N04_fremde_anzeigenamen_lesen(app_db, welt):
    als(app_db, welt["Clara"])

    namen = app_db.execute("SELECT anzeigename FROM nutzer").fetchall()

    assert namen == [("Clara",)]


def test_N05_mitglieder_sehen_namen_nur_aus_gemeinsamen_sammlungen(app_db, welt):
    als(app_db, welt["Ben"])

    namen = {z[0] for z in app_db.execute("SELECT anzeigename FROM nutzer")}

    assert namen == {"Anna", "Ben", "Dora"}  # nicht Clara, nicht Emil (ausgetreten)


def test_N06_ohne_nutzerkontext_ist_nichts_sichtbar(app_db, welt):
    for tabelle in ["nutzer", "sammlung", "mitgliedschaft", "eintrag", "erfassung"]:
        assert anzahl(app_db, f"SELECT count(*) FROM {tabelle}") == 0, tabelle


def test_N07_tokens_lesen(app_db, welt):
    als(app_db, welt["Clara"])

    with pytest.raises(psycopg.errors.InsufficientPrivilege, match=KEIN_RECHT):
        app_db.execute("SELECT * FROM zugang")


def test_N08_ausgetretenes_mitglied_liest_weiter(app_db, welt):
    als(app_db, welt["Emil"])

    assert anzahl(app_db, "SELECT count(*) FROM sammlung WHERE id = %s", welt["A"]) == 0
    assert anzahl(app_db, "SELECT count(*) FROM eintrag WHERE sammlung_id = %s", welt["A"]) == 0
    assert anzahl(app_db, "SELECT count(*) FROM erfassung WHERE sammlung_id = %s", welt["A"]) == 0


# --- Schreiben -----------------------------------------------------------------

def test_N09_sich_selbst_in_fremde_sammlung_eintragen(app_db, welt):
    als(app_db, welt["Clara"])

    with pytest.raises(psycopg.errors.InsufficientPrivilege, match=RLS_VERLETZT):
        app_db.execute(
            "INSERT INTO mitgliedschaft (nutzer_id, sammlung_id) VALUES (%s, %s)",
            (welt["Clara"], welt["A"]),
        )


def test_N10_ausgetretenes_mitglied_tritt_selbst_wieder_bei(app_db, welt):
    als(app_db, welt["Emil"])

    with pytest.raises(psycopg.errors.InsufficientPrivilege, match=RLS_VERLETZT):
        app_db.execute(
            "INSERT INTO mitgliedschaft (nutzer_id, sammlung_id) VALUES (%s, %s)",
            (welt["Emil"], welt["A"]),
        )


def test_N11_eintrag_in_fremde_sammlung_schreiben(app_db, welt):
    als(app_db, welt["Clara"])
    jetzt = datetime.now(timezone.utc)

    with pytest.raises(psycopg.errors.InsufficientPrivilege, match=RLS_VERLETZT):
        app_db.execute(
            "INSERT INTO erfassung (id, sammlung_id, kennzeichen, erfasst_am, erfasst_von) "
            "VALUES (gen_random_uuid(), %s, 'D AB 1234', %s, %s)",
            (welt["A"], jetzt, welt["Clara"]),
        )


def test_N12_sammlung_mit_gefaelschtem_ersteller_anlegen(app_db, welt):
    als(app_db, welt["Clara"])

    with pytest.raises(psycopg.errors.InsufficientPrivilege, match=RLS_VERLETZT):
        app_db.execute(
            "INSERT INTO sammlung (kriterium, bezeichnung, erstellt_von) VALUES ('XY', 'x', %s)",
            (welt["Anna"],),
        )


def test_N13_fremde_sammlung_loeschen(app_db, db, welt):
    als(app_db, welt["Clara"])

    geloescht = app_db.execute("DELETE FROM sammlung WHERE id = %s", (welt["A"],)).rowcount
    app_db.commit()

    assert geloescht == 0
    assert anzahl(db, "SELECT count(*) FROM sammlung WHERE id = %s", welt["A"]) == 1


def test_N14_fremde_eintraege_als_geloescht_markieren(app_db, db, welt):
    als(app_db, welt["Clara"])

    geaendert = app_db.execute(
        "UPDATE erfassung SET entfernt_am = now() WHERE sammlung_id = %s", (welt["A"],)
    ).rowcount
    app_db.commit()

    assert geaendert == 0
    assert anzahl(db, "SELECT count(*) FROM erfassung WHERE entfernt_am IS NOT NULL") == 0


def test_N15_eigenen_eintrag_in_fremde_sammlung_verschieben(app_db, welt):
    als(app_db, welt["Clara"])

    with pytest.raises(psycopg.errors.InsufficientPrivilege, match=RLS_VERLETZT):
        app_db.execute(
            "UPDATE eintrag SET sammlung_id = %s WHERE sammlung_id = %s",
            (welt["A"], welt["C"]),
        )


def test_N16_mitglied_entfernt_anderes_mitglied(app_db, db, welt):
    als(app_db, welt["Ben"])  # Mitglied, aber nicht Ersteller

    geloescht = app_db.execute(
        "DELETE FROM mitgliedschaft WHERE sammlung_id = %s AND nutzer_id = %s",
        (welt["A"], welt["Dora"]),
    ).rowcount
    app_db.commit()

    assert geloescht == 0
    assert anzahl(db, "SELECT count(*) FROM mitgliedschaft WHERE sammlung_id = %s", welt["A"]) == 3


def test_N17_ersteller_tritt_aus(app_db, db, welt):
    als(app_db, welt["Anna"])

    geloescht = app_db.execute(
        "DELETE FROM mitgliedschaft WHERE sammlung_id = %s AND nutzer_id = %s",
        (welt["A"], welt["Anna"]),
    ).rowcount
    app_db.commit()

    assert geloescht == 0


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO nutzer (anzeigename) VALUES ('Mallory')",
        "UPDATE sammlung SET erstellt_von = app_nutzer()",        # sich zum Ersteller machen
        "UPDATE mitgliedschaft SET sammlung_id = sammlung_id",     # Mitgliedschaft umhängen
        "DELETE FROM eintrag",                                     # physisch löschen
        "DELETE FROM erfassung",                                   # physisch löschen
        "INSERT INTO zugang (token_hash, nutzer_id) VALUES ('x', app_nutzer())",
    ],
    ids=["nutzer_anlegen", "ersteller_aendern", "mitgliedschaft_aendern",
         "eintrag_physisch_loeschen", "erfassung_physisch_loeschen", "token_anlegen"],
)
def test_N18_aktionen_ohne_tabellenrecht(app_db, welt, sql):
    als(app_db, welt["Clara"])

    with pytest.raises(psycopg.errors.InsufficientPrivilege, match=KEIN_RECHT):
        app_db.execute(sql)


# --- Existenz fremder Sammlungen (FA-03) ---------------------------------------

def test_N19_fremde_und_ausgedachte_sammlung_liefern_gleichen_fehler(app_db, welt):
    als(app_db, welt["Clara"])
    meldungen = []
    for sammlung_id in [welt["A"], str(uuid.uuid4())]:
        with pytest.raises(psycopg.errors.InsufficientPrivilege) as fehler:
            app_db.execute(
                "INSERT INTO mitgliedschaft (nutzer_id, sammlung_id) VALUES (%s, %s)",
                (welt["Clara"], sammlung_id),
            )
        meldungen.append(str(fehler.value))
        app_db.rollback()
        als(app_db, welt["Clara"])

    assert meldungen[0] == meldungen[1]


# --- Rolle und Nutzerkontext ---------------------------------------------------

def test_N20_nutzerkontext_gilt_nur_fuer_eine_transaktion(app_db, welt):
    als(app_db, welt["Anna"])
    assert anzahl(app_db, "SELECT count(*) FROM sammlung") == 1
    app_db.commit()

    assert anzahl(app_db, "SELECT count(*) FROM sammlung") == 0


def test_N21_ungueltiger_nutzerkontext_zeigt_nichts(app_db, welt):
    als(app_db, "kein-uuid")

    with pytest.raises(psycopg.errors.InvalidTextRepresentation):
        app_db.execute("SELECT * FROM sammlung").fetchall()


def test_N22_rls_ausschalten(app_db, welt):
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="must be owner"):
        app_db.execute("ALTER TABLE sammlung DISABLE ROW LEVEL SECURITY")


def test_N23_zu_superuser_wechseln(app_db, welt):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        app_db.execute("SET ROLE postgres")


def test_N24_row_security_abschalten(app_db, welt):
    # Ohne BYPASSRLS führt row_security = off nicht zu "alles sehen",
    # sondern zu einem Fehler.
    app_db.execute("SET row_security = off")

    with pytest.raises(psycopg.errors.InsufficientPrivilege, match=RLS_VERLETZT):
        app_db.execute("SELECT * FROM sammlung").fetchall()


def test_N25_tokens_raten(app_db, welt):
    zufall = uuid.uuid4().bytes + uuid.uuid4().bytes

    assert app_db.execute("SELECT nutzer_zu_token(%s)", (zufall,)).fetchone()[0] is None


# --- Einträge und Erfassungen (Migrationen 0004 und 0007) ------------------------

def test_N26_erfassung_im_namen_eines_anderen_anlegen(app_db, welt):
    als(app_db, welt["Ben"])  # Mitglied von A
    jetzt = datetime.now(timezone.utc)

    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="eigenen Namen"):
        app_db.execute(
            "INSERT INTO erfassung (id, sammlung_id, kennzeichen, erfasst_am, erfasst_von) "
            "VALUES (gen_random_uuid(), %s, 'D AB 1234', %s, %s)",
            (welt["A"], jetzt, welt["Anna"]),
        )


def test_N27_urheber_einer_erfassung_aendern(app_db, welt):
    als(app_db, welt["Ben"])

    with pytest.raises(psycopg.errors.CheckViolation, match="nur entfernt"):
        app_db.execute(
            "UPDATE erfassung SET erfasst_von = %s WHERE sammlung_id = %s",
            (welt["Ben"], welt["A"]),
        )


def test_N28_kennzeichen_in_unpassende_sammlung(app_db, welt):
    als(app_db, welt["Anna"])

    with pytest.raises(psycopg.errors.CheckViolation, match="passt nicht"):
        app_db.execute(
            "SELECT erfassung_hinzufuegen(gen_random_uuid(), %s, 'K CD 1', now())", (welt["A"],)
        )


def test_N29_erfassung_in_fremder_sammlung_ueber_die_funktion(app_db, welt):
    als(app_db, welt["Clara"])

    with pytest.raises(psycopg.errors.InsufficientPrivilege, match=RLS_VERLETZT):
        app_db.execute(
            "SELECT erfassung_hinzufuegen(gen_random_uuid(), %s, 'D AB 7', now())", (welt["A"],)
        )


def test_N30_fremde_erfassung_ueber_die_funktion_entfernen(app_db, db, welt):
    als(app_db, welt["Clara"])

    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="Kein Zugriff"):
        app_db.execute(
            "SELECT erfassungen_entfernen(%s, 'D AB 1234', ARRAY[%s]::uuid[])",
            (welt["A"], welt["erfassung_A"]),
        )
    assert anzahl(db, "SELECT count(*) FROM erfassung WHERE entfernt_am IS NOT NULL") == 0


def test_N31_entfernte_erfassung_wiederherstellen(app_db, db, welt):
    als(app_db, welt["Ben"])
    app_db.execute(
        "SELECT erfassungen_entfernen(%s, 'D AB 1234', ARRAY[%s]::uuid[])", (welt["A"], welt["erfassung_A"])
    )
    app_db.execute("UPDATE erfassung SET entfernt_am = NULL WHERE sammlung_id = %s", (welt["A"],))
    app_db.commit()

    assert anzahl(db, "SELECT count(*) FROM erfassung WHERE entfernt_am IS NULL AND sammlung_id = %s",
                  welt["A"]) == 0


def test_N32_fremde_kennung_wiederverwenden(app_db, db, welt):
    """Wer die Kennung einer fremden Erfassung kennt, kann sie nicht für eine
    eigene Erfassung benutzen und so die fremde unterdrücken."""
    als(app_db, welt["Clara"])

    with pytest.raises(psycopg.errors.UniqueViolation):
        app_db.execute(
            "SELECT erfassung_hinzufuegen(%s, %s, 'K CD 1', now())", (welt["erfassung_A"], welt["C"])
        )


# --- Grenzen (dokumentieren, was die Datenbank NICHT verhindert) ---------------
# Diese Tests bestehen, wenn der Angriff GELINGT. Sie halten fest, wo der Schutz
# außerhalb der Datenbank liegen muss (Kapitel 6.3).

def test_G01_grenze_kontext_ist_mit_api_zugang_frei_setzbar(app_db, welt):
    """Wer die Zugangsdaten von app_user hat, kann sich als beliebiger Nutzer
    ausgeben. Die Datenbank vertraut dem Nutzerkontext; dass er stimmt, stellt
    die API über das Token sicher. Die Zugangsdaten von app_user sind daher
    geheim zu halten (nur der Server kennt sie)."""
    als(app_db, welt["Anna"])

    assert anzahl(app_db, "SELECT count(*) FROM sammlung WHERE id = %s", welt["A"]) == 1


def test_G02_grenze_bekannte_sammlungs_id_ist_bestaetigbar(app_db, welt):
    """Wer eine fremde Sammlungs-ID bereits kennt, kann ihre Existenz bestätigen:
    Anlegen mit dieser ID scheitert an der Eindeutigkeit. Inhalte bleiben
    unsichtbar; eine ID zu erraten ist bei UUIDs (122 Zufallsbits) praktisch
    ausgeschlossen."""
    als(app_db, welt["Clara"])

    with pytest.raises(psycopg.errors.UniqueViolation):
        app_db.execute(
            "INSERT INTO sammlung (id, kriterium, bezeichnung, erstellt_von) VALUES (%s, 'XY', 'x', %s)",
            (welt["A"], welt["Clara"]),
        )


def test_G03_grenze_frueherer_zeitpunkt_ist_behauptbar(app_db, db, welt):
    """Der Erfassungszeitpunkt kommt vom Gerät. Wer einen früheren Zeitpunkt
    angibt, wird als erster Erfasser angezeigt. Die Datenbank verhindert nur
    Zeitpunkte aus der Zukunft (Grenze für Kapitel 6.3). Ob ein Eintrag sichtbar
    ist, hängt seit Migration 0007 aber nicht mehr vom Zeitpunkt ab."""
    als(app_db, welt["Ben"])
    app_db.execute(
        "SELECT erfassung_hinzufuegen(gen_random_uuid(), %s, 'D AB 1234', '2000-01-01')", (welt["A"],)
    )
    app_db.commit()

    erster = db.execute(
        "SELECT erfasst_von::text FROM erfassung WHERE sammlung_id = %s ORDER BY erfasst_am LIMIT 1",
        (welt["A"],),
    ).fetchone()[0]
    assert erster == welt["Ben"]
