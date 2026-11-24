"""Abläufe der App mit toga_dummy (ohne Bildschirm). Der Server wird ersetzt."""

import asyncio

import pytest

from kennzeichen_app import app as app_modul
from kennzeichen_app.app import KennzeichenApp
from kennzeichen_client import verwaltung
from kennzeichen_client.sync import Abgleich, PullBericht, PushBericht, VerbindungsFehler

ANNA = "00000000-0000-0000-0000-00000000000a"


def neue_app():
    return KennzeichenApp(formal_name="Kennzeichen", app_id="de.felixthoben.kennzeichen-app")


def einzeilig(text):
    """Text ohne die Zeilenumbrüche, die die App für die Anzeige einfügt."""
    return " ".join(text.split())


def texte_der_ansicht(app):
    """Alle Texte (Labels, Knöpfe) der Ansicht, auch in verschachtelten Zeilen."""
    def alle(widget):
        yield widget
        for kind in getattr(widget, "children", []):
            yield from alle(kind)
    return [w.text for w in alle(app.main_window.content) if hasattr(w, "text")]


@pytest.fixture
def angemeldet(heimat):
    """Eine App, auf der Anna schon registriert ist."""
    app = neue_app()
    app.db.anmelden("http://server", ANNA, "geheim")
    app.startseite_zeigen()
    return app


@pytest.fixture
def server(monkeypatch):
    """Ersetzt den Abgleich; aufrufe zählt mit, fehler lässt ihn scheitern."""
    zustand = {"aufrufe": 0, "fehler": None}

    def abgleichen(db):
        zustand["aufrufe"] += 1
        if zustand["fehler"]:
            raise zustand["fehler"]
        db.stand_setzen(db.stand())   # schreibt: klappt nur mit eigener Verbindung im Thread
        return Abgleich(PushBericht(db.anzahl_ausstehend()), PullBericht(False, 0))

    monkeypatch.setattr(app_modul, "abgleichen_und_namen", abgleichen)
    return zustand


def test_ohne_anmeldung_erscheint_die_registrierung(heimat):
    app = neue_app()

    assert "Willkommen" in texte_der_ansicht(app)


def test_registrieren_ohne_angaben(heimat):
    app = neue_app()

    asyncio.run(app.registrieren(None))

    assert app.anmeldung_meldung.text.startswith("Bitte Server")


def test_registrieren_fuehrt_zur_startseite(heimat, server, monkeypatch):
    def registrieren(db, url, name):
        db.anmelden(url, ANNA, "geheim")
        return ANNA

    monkeypatch.setattr(verwaltung, "registrieren", registrieren)
    app = neue_app()
    app.server_eingabe.value, app.name_eingabe.value = "http://server", "Anna"

    asyncio.run(app.registrieren(None))

    assert "Meine Sammlungen" in texte_der_ansicht(app)
    assert server["aufrufe"] == 1                       # gleich danach abgeglichen
    assert neue_app().db.token() == "geheim"            # übersteht einen Neustart


def test_erfassen_ohne_passende_sammlung(angemeldet):
    angemeldet.erfassen_eingabe.value = "D AB 1"

    angemeldet.erfassen(None)

    assert "Keine passende eigene Sammlung" in angemeldet.meldung.text   # FA-08


def test_sammlung_anlegen_und_erfassen(angemeldet):
    angemeldet.neue_sammlung_zeigen()
    angemeldet.kriterium_eingabe.value, angemeldet.bezeichnung_eingabe.value = "ab", "Familie"
    angemeldet.sammlung_anlegen(None)

    angemeldet.erfassen_eingabe.value = "d-ab 1"
    angemeldet.erfassen(None)
    angemeldet.erfassen_eingabe.value = "D AB 1"
    angemeldet.erfassen(None)

    assert angemeldet.meldung.text == "D AB 1: schon von dir erfasst in Familie"
    (zeile,) = angemeldet.sammlungen_liste.data
    assert (zeile.title, zeile.subtitle) == ("Familie", "Kriterium AB · 1 Kennzeichen")
    assert angemeldet.status.text.startswith("2 Änderungen ausstehend")  # FA-13


def test_ungueltige_sammlung(angemeldet):
    angemeldet.neue_sammlung_zeigen()
    angemeldet.kriterium_eingabe.value, angemeldet.bezeichnung_eingabe.value = "ABC", "x"

    angemeldet.sammlung_anlegen(None)

    assert "Kriterium" in angemeldet.neu_meldung.text


def test_abgleichen(angemeldet, server):
    asyncio.run(angemeldet.abgleichen(None))

    assert server["aufrufe"] == 1
    assert angemeldet.meldung.text.startswith("Abgeglichen")
    assert angemeldet.abgleichen_knopf.enabled


def test_abgleichen_ohne_netz(angemeldet, server):
    server["fehler"] = VerbindungsFehler("kein Netz")

    asyncio.run(angemeldet.abgleichen(None))

    assert "nicht erreichbar" in angemeldet.meldung.text
    assert angemeldet.status.text.endswith("offline")
    assert angemeldet.abgleichen_knopf.enabled


# --- Sammlung, Mitglieder, Profil (16.11.) ---------------------------------------

from types import SimpleNamespace  # noqa: E402

from kennzeichen_app import texte  # noqa: E402
from kennzeichen_client import aktionen  # noqa: E402
from kennzeichen_client.modell import Mitglied, Sammlung  # noqa: E402

BEN = "00000000-0000-0000-0000-00000000000b"
FAMILIE = Sammlung("10000000-0000-0000-0000-000000000001", "AB", "Familie", ANNA)
UNI = Sammlung("10000000-0000-0000-0000-000000000002", "AB", "Uni", ANNA)
VON_BEN = Sammlung("10000000-0000-0000-0000-000000000003", "XY", "Bens Liste", BEN)


@pytest.fixture
def mit_sammlungen(angemeldet):
    """Familie und Uni (beide Kriterium AB, schon auf dem Server) mit zwei Kennzeichen."""
    for s in (FAMILIE, UNI, VON_BEN):
        angemeldet.db.sammlung_speichern(s)   # direkt gespeichert = wie nach einem Pull
    aktionen.erfassen(angemeldet.db, "D AB 1")
    aktionen.erfassen(angemeldet.db, "D AB 22")
    angemeldet.startseite_zeigen()
    return angemeldet


@pytest.fixture
def verwaltung_fake(monkeypatch):
    """Ersetzt die Server-Aufrufe aus verwaltung. aufrufe protokolliert sie,
    fehler lässt sie scheitern. Laufen wie echt im Hintergrund-Thread."""
    zustand = {"aufrufe": [], "fehler": None}

    def ersatz(name, wirkung=None):
        def funktion(db, verbindung, *args):
            zustand["aufrufe"].append((name, *args))
            if zustand["fehler"]:
                raise zustand["fehler"]
            if wirkung:
                wirkung(db, *args)
        monkeypatch.setattr(verwaltung, name, funktion)

    def mitglieder(db, sammlung_id):
        erstellt_von = next(s.erstellt_von for s in db.sammlungen() if s.id == sammlung_id)
        db.mitglieder_speichern(sammlung_id, [Mitglied(ANNA, "Anna", erstellt_von == ANNA),
                                              Mitglied(BEN, "Ben", erstellt_von == BEN)])

    ersatz("mitglieder", mitglieder)
    ersatz("einladen")
    ersatz("mitglied_entfernen")
    ersatz("austreten", verwaltung._lokal_entfernen)
    ersatz("sammlung_loeschen", verwaltung._lokal_entfernen)
    return zustand


def zeilen(liste):
    return [(z.title, z.subtitle) for z in liste.data]


def antworten(app, *werte):
    """Vorbereitete Antworten auf Rückfragen (OK = True, Abbrechen = False)."""
    app.main_window._impl.dialog_responses["ConfirmDialog"] = list(werte)


def test_sammlung_waehlen_zeigt_eintraege(mit_sammlungen):
    app = mit_sammlungen
    familie = next(z for z in app.sammlungen_liste.data if z.title == "Familie")

    app.sammlung_gewaehlt(SimpleNamespace(selection=familie))

    assert app.titel.text == "Familie"
    assert app.untertitel.text == "Kriterium AB · 2 Kennzeichen"
    assert [t for t, _ in zeilen(app.eintraege_liste)] == ["D AB 1", "D AB 22"]
    assert all(u.startswith("von dir am ") for _, u in zeilen(app.eintraege_liste))


def test_suche_filtert(mit_sammlungen):
    app = mit_sammlungen
    app.sammlung_zeigen(FAMILIE.id)

    app.suche.value = "ab 22"
    app.sammlung_aktualisieren()
    assert [t for t, _ in zeilen(app.eintraege_liste)] == ["D AB 22"]

    app.suche.value = "XY"
    app.sammlung_aktualisieren()
    assert app.leer.text == "Kein Kennzeichen passt zur Suche."


def test_loeschen_wirkt_nur_in_dieser_sammlung(mit_sammlungen):
    app = mit_sammlungen
    app.sammlung_zeigen(FAMILIE.id)
    zeile = app.eintraege_liste.data[0]

    app.eintrag_loeschen(app.eintraege_liste, row=zeile)

    assert app.meldung.text == "D AB 1 gelöscht (nur in Familie)."
    assert [t for t, _ in zeilen(app.eintraege_liste)] == ["D AB 22"]
    assert [e.kennzeichen for e in app.db.eintraege(UNI.id)] == ["D AB 1", "D AB 22"]   # FA-09
    assert app.db.ausstehende_operationen()[-1].art == "loeschen"                        # geht beim Abgleich raus


def test_leere_sammlung(angemeldet):
    angemeldet.db.sammlung_speichern(FAMILIE)

    angemeldet.sammlung_zeigen(FAMILIE.id)

    assert einzeilig(angemeldet.leer.text) == "Noch keine Kennzeichen in dieser Sammlung."


def test_sammlung_beim_abgleich_entfernt(mit_sammlungen, server, monkeypatch):
    app = mit_sammlungen
    app.sammlung_zeigen(FAMILIE.id)

    def abgleichen(db):   # z. B. vom Ersteller gelöscht
        db.sammlung_entfernen(FAMILIE.id)
        return Abgleich(PushBericht(), PullBericht(False, 0, sammlungen_weg=[FAMILIE.id]))

    monkeypatch.setattr(app_modul, "abgleichen_und_namen", abgleichen)
    asyncio.run(app.abgleichen(app.eintraege_liste))

    assert "Meine Sammlungen" in texte_der_ansicht(app)
    assert einzeilig(app.meldung.text) == einzeilig(texte.NICHT_MEHR_VERFUEGBAR)


def test_mitglieder_als_ersteller(mit_sammlungen, verwaltung_fake):
    app = mit_sammlungen
    app.sammlung_zeigen(FAMILIE.id)

    asyncio.run(app.mitglieder_zeigen(None))

    assert app.titel.text == "Mitglieder: Familie"
    assert zeilen(app.mitglieder_liste) == [("Anna (du)", "Ersteller"), ("Ben", "Mitglied")]
    assert app.mitglieder_liste.on_primary_action._raw is not None      # Wischen = Entfernen
    assert "Sammlung löschen" in texte_der_ansicht(app)


def test_mitglieder_als_mitglied(mit_sammlungen, verwaltung_fake):
    app = mit_sammlungen
    app.sammlung_zeigen(VON_BEN.id)

    asyncio.run(app.mitglieder_zeigen(None))

    assert zeilen(app.mitglieder_liste) == [("Ben", "Ersteller"), ("Anna (du)", "Mitglied")]
    assert app.mitglieder_liste.on_primary_action._raw is None          # nur der Ersteller entfernt
    assert "Austreten" in texte_der_ansicht(app)


def test_einladen(mit_sammlungen, verwaltung_fake):
    app = mit_sammlungen
    app.sammlung_zeigen(FAMILIE.id)
    asyncio.run(app.mitglieder_zeigen(None))

    app.einladen_eingabe.value = "keine-id"
    asyncio.run(app.einladen(None))
    assert app.meldung.text.startswith("Das ist keine Nutzer-ID")

    app.einladen_eingabe.value = f"  {BEN.upper()} "
    asyncio.run(app.einladen(None))
    assert ("einladen", FAMILIE.id, BEN) in verwaltung_fake["aufrufe"]   # Normalform
    assert app.meldung.text.startswith("Eingeladen")
    assert app.einladen_eingabe.value == ""


def test_offline_angelegte_sammlung_erst_abgleichen(angemeldet, verwaltung_fake):
    sammlung = aktionen.sammlung_anlegen(angemeldet.db, "CD", "Neu")
    angemeldet.sammlung_zeigen(sammlung.id)

    asyncio.run(angemeldet.mitglieder_zeigen(None))
    angemeldet.einladen_eingabe.value = BEN
    asyncio.run(angemeldet.einladen(None))

    assert einzeilig(angemeldet.meldung.text) == einzeilig(texte.NOCH_NICHT_ABGEGLICHEN)
    assert verwaltung_fake["aufrufe"] == []                              # kein Server-Aufruf


def test_mitglied_entfernen_mit_rueckfrage(mit_sammlungen, verwaltung_fake):
    app = mit_sammlungen
    app.sammlung_zeigen(FAMILIE.id)
    asyncio.run(app.mitglieder_zeigen(None))
    ben = app.mitglieder_liste.data[1]
    antworten(app, False, True)

    asyncio.run(app.mitglied_entfernen(app.mitglieder_liste, row=ben))   # Abbrechen
    assert ("mitglied_entfernen", FAMILIE.id, BEN) not in verwaltung_fake["aufrufe"]

    asyncio.run(app.mitglied_entfernen(app.mitglieder_liste, row=ben))   # OK
    assert ("mitglied_entfernen", FAMILIE.id, BEN) in verwaltung_fake["aufrufe"]
    assert app.meldung.text.startswith("Ben entfernt")


def test_ersteller_kann_sich_nicht_entfernen(mit_sammlungen, verwaltung_fake):
    app = mit_sammlungen
    app.sammlung_zeigen(FAMILIE.id)
    asyncio.run(app.mitglieder_zeigen(None))

    asyncio.run(app.mitglied_entfernen(app.mitglieder_liste, row=app.mitglieder_liste.data[0]))

    assert app.meldung.text.startswith("Als Ersteller")


def test_austreten_entfernt_sammlung_vom_geraet(mit_sammlungen, verwaltung_fake):
    app = mit_sammlungen
    aktionen.erfassen(app.db, "D XY 5")
    app.sammlung_zeigen(VON_BEN.id)
    asyncio.run(app.mitglieder_zeigen(None))
    antworten(app, True)

    asyncio.run(app.austreten(None))

    assert "Meine Sammlungen" in texte_der_ansicht(app)
    assert app.meldung.text == "Ausgetreten."
    assert VON_BEN.id not in [s.id for s in app.db.sammlungen()]
    assert app.db.eintraege(VON_BEN.id) == []                            # NFA-03
    assert all(op.sammlung_id != VON_BEN.id for op in app.db.ausstehende_operationen())


def test_sammlung_loeschen(mit_sammlungen, verwaltung_fake):
    app = mit_sammlungen
    app.sammlung_zeigen(FAMILIE.id)
    asyncio.run(app.mitglieder_zeigen(None))
    antworten(app, True)

    asyncio.run(app.sammlung_loeschen(None))

    assert app.meldung.text == "Sammlung gelöscht."
    assert [s.bezeichnung for s in app.db.sammlungen()] == ["Uni", "Bens Liste"]


def test_verwaltung_ohne_netz(mit_sammlungen, verwaltung_fake):
    app = mit_sammlungen
    app.sammlung_zeigen(FAMILIE.id)
    verwaltung_fake["fehler"] = VerbindungsFehler("kein Netz")

    asyncio.run(app.mitglieder_zeigen(None))
    app.einladen_eingabe.value = BEN
    asyncio.run(app.einladen(None))

    assert "nicht erreichbar" in app.meldung.text
    assert app.einladen_eingabe.value == BEN                              # Eingabe bleibt stehen


def test_profil(angemeldet):
    angemeldet.profil_zeigen()
    assert angemeldet.id_feld.value == ANNA

    angemeldet.server_feld.value = "192.168.0.5"
    angemeldet.server_speichern(None)
    assert angemeldet.profil_meldung.text.startswith("Bitte eine Adresse")
    assert angemeldet.db.server_url() == "http://server"

    angemeldet.server_feld.value = " http://192.168.0.5:8000/ "
    angemeldet.server_speichern(None)
    assert neue_app().db.server_url() == "http://192.168.0.5:8000"       # übersteht einen Neustart


# --- Automatischer Abgleich (17.11.) ----------------------------------------------

async def bis(bedingung, zeitlimit=2.0):
    """Wartet, bis bedingung() zutrifft (höchstens zeitlimit Sekunden)."""
    for _ in range(int(zeitlimit / 0.01)):
        if bedingung():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("Bedingung nicht erreicht")


def im_hintergrund_laufen_lassen(app, ablauf):
    """Startet die Abgleich-Schleife der App, führt ablauf() aus und beendet sie."""
    async def szenario():
        schleife = asyncio.create_task(app.hintergrund_abgleich())
        try:
            await ablauf()
        finally:
            schleife.cancel()
    asyncio.run(szenario())


@pytest.fixture
def takt(monkeypatch):
    """Kurze Zeiten statt 60 s / 1 s, damit die Tests schnell laufen."""
    def setzen(alle, buendeln=0):
        monkeypatch.setattr(app_modul, "ABGLEICH_ALLE", alle)
        monkeypatch.setattr(app_modul, "BUENDELN", buendeln)
    return setzen


def test_abgleich_direkt_beim_start(angemeldet, server, takt):
    takt(alle=60)

    async def ablauf():
        await bis(lambda: server["aufrufe"] == 1)

    im_hintergrund_laufen_lassen(angemeldet, ablauf)


def test_ohne_anmeldung_kein_abgleich(heimat, server, takt):
    takt(alle=0.02)
    app = neue_app()

    async def ablauf():
        await asyncio.sleep(0.1)

    im_hintergrund_laufen_lassen(app, ablauf)
    assert server["aufrufe"] == 0


def test_aenderung_stoesst_abgleich_an(mit_sammlungen, server, takt):
    takt(alle=60)    # ohne Anstoß käme der nächste Abgleich erst in einer Minute
    app = mit_sammlungen

    async def ablauf():
        await bis(lambda: server["aufrufe"] == 1)
        app.erfassen_eingabe.value = "D AB 333"
        app.erfassen(None)
        await bis(lambda: server["aufrufe"] == 2)

    im_hintergrund_laufen_lassen(app, ablauf)


def test_loeschen_stoesst_abgleich_an(mit_sammlungen, server, takt):
    takt(alle=60)
    app = mit_sammlungen
    app.sammlung_zeigen(FAMILIE.id)

    async def ablauf():
        await bis(lambda: server["aufrufe"] == 1)
        app.eintrag_loeschen(app.eintraege_liste, row=app.eintraege_liste.data[0])
        await bis(lambda: server["aufrufe"] == 2)

    im_hintergrund_laufen_lassen(app, ablauf)


def test_regelmaessig_ohne_aenderung(angemeldet, server, takt):
    takt(alle=0.02)   # steht für 60 s

    async def ablauf():
        await bis(lambda: server["aufrufe"] >= 3)

    im_hintergrund_laufen_lassen(angemeldet, ablauf)


def test_mehrere_aenderungen_werden_gebuendelt(mit_sammlungen, server, takt):
    takt(alle=60, buendeln=0.2)
    app = mit_sammlungen

    async def ablauf():
        await bis(lambda: server["aufrufe"] == 1)
        for kennzeichen in ("D AB 7", "D AB 8", "D AB 9"):   # kurz nacheinander
            app.erfassen_eingabe.value = kennzeichen
            app.erfassen(None)
            await asyncio.sleep(0.03)
        await bis(lambda: server["aufrufe"] == 2)
        await asyncio.sleep(0.3)
        assert server["aufrufe"] == 2          # ein Abgleich für alle drei

    im_hintergrund_laufen_lassen(app, ablauf)


def test_automatisch_offline_ist_leise(mit_sammlungen, server):
    app = mit_sammlungen
    app.erfassen_eingabe.value = "D AB 4"
    app.erfassen(None)
    server["fehler"] = VerbindungsFehler("kein Netz")

    asyncio.run(app.abgleichen(None, automatisch=True))

    assert app.meldung.text == "D AB 4: erfasst in Familie, Uni"   # Rückmeldung bleibt stehen
    assert app.status.text.endswith("offline")


def test_automatisch_meldet_abgelehnte(mit_sammlungen, monkeypatch):
    app = mit_sammlungen
    op = app.db.ausstehende_operationen()[0]
    monkeypatch.setattr(app_modul, "abgleichen_und_namen",
                        lambda db: Abgleich(PushBericht(0, [(op, "kein_zugriff")]), PullBericht(False, 0)))

    asyncio.run(app.abgleichen(None, automatisch=True))

    assert "abgelehnt (kein Zugriff mehr auf die Sammlung)" in einzeilig(app.meldung.text)


def test_automatisch_ohne_neues_laesst_liste_stehen(mit_sammlungen, monkeypatch):
    app = mit_sammlungen
    app.sammlung_zeigen(FAMILIE.id)
    liste_vorher = app.eintraege_liste.data
    monkeypatch.setattr(app_modul, "abgleichen_und_namen",
                        lambda db: Abgleich(PushBericht(0), PullBericht(False, 0)))

    asyncio.run(app.abgleichen(None, automatisch=True))

    assert app.eintraege_liste.data is liste_vorher             # nicht neu befüllt


# --- Fehlerfälle (17.11.) ------------------------------------------------------------

from kennzeichen_client.sync import ServerFehler  # noqa: E402
from kennzeichen_client.zuordnung import KeinePassendeSammlung  # noqa: E402


def test_automatisch_meldet_ungueltige_anmeldung(angemeldet, server):
    server["fehler"] = ServerFehler(401, "Ungültiges Token")

    asyncio.run(angemeldet.abgleichen(None, automatisch=True))

    assert "abmelden und neu registrieren" in angemeldet.meldung.text   # anders als offline: nicht leise
    assert not angemeldet.offline


def test_abmelden_setzt_geraet_zurueck(mit_sammlungen):
    app = mit_sammlungen
    app.profil_zeigen()
    antworten(app, False, True)

    asyncio.run(app.abmelden(None))                 # Abbrechen
    assert app.db.token() == "geheim"

    asyncio.run(app.abmelden(None))                 # OK
    assert "Willkommen" in texte_der_ansicht(app)
    assert app.db.token() is None and app.db.sammlungen() == []
    assert neue_app().db.sammlungen() == []         # auch nach Neustart weg


def test_abmelden_nennt_verlorene_aenderungen(mit_sammlungen):
    app = mit_sammlungen
    app.profil_zeigen()
    fragen = []

    async def bestaetigen(titel, frage):
        fragen.append(frage)
        return False

    app.bestaetigen = bestaetigen
    asyncio.run(app.abmelden(None))

    assert "4 noch nicht übertragene Änderung(en) gehen verloren" in fragen[0]
    assert app.db.anzahl_ausstehend() == 4          # Abbrechen: nichts gelöscht


def test_abmelden_nicht_waehrend_abgleich(mit_sammlungen):
    app = mit_sammlungen
    app.profil_zeigen()
    antworten(app, True)
    app.gleicht_ab = True

    asyncio.run(app.abmelden(None))

    assert app.profil_meldung.text.startswith("Gerade läuft ein Abgleich")
    assert app.db.token() == "geheim"


def test_server_speichern_stoesst_abgleich_an(angemeldet):
    angemeldet.profil_zeigen()
    angemeldet.server_feld.value = "http://192.168.0.5:8000"

    angemeldet.server_speichern(None)

    assert angemeldet.anlass.is_set()


def test_lange_texte_werden_umgebrochen(angemeldet):
    """Befund auf dem iPhone: Labels brechen auf iOS nicht von allein um."""
    angemeldet.profil_zeigen()
    hinweis = next(t for t in texte_der_ansicht(angemeldet) if t.startswith("Deine Nutzer-ID"))
    assert max(len(zeile) for zeile in hinweis.split("\n")) <= texte.BREITE

    angemeldet.startseite_zeigen()
    angemeldet.meldung.text = texte.fehler(KeinePassendeSammlung())
    assert all(len(zeile) <= texte.BREITE for zeile in angemeldet.meldung.text.split("\n"))


def test_datenbank_im_geschuetzten_ordner(heimat):
    app = neue_app()

    assert app.db_pfad.parent.name == "daten"
    assert app.db_pfad.exists()


# --- Anmelden mit Zugangsschlüssel (23.11.) --------------------------------------------

def test_schluessel_erst_nach_tippen_sichtbar(angemeldet):
    angemeldet.profil_zeigen()
    assert "geheim" not in [getattr(w, "value", None) for w in angemeldet.schluessel_bereich.children]

    angemeldet.schluessel_zeigen(None)

    assert angemeldet.schluessel_feld.value == "geheim"
    assert angemeldet.schluessel_feld.readonly


def test_anmelden_ohne_angaben(heimat):
    app = neue_app()

    asyncio.run(app.anmelden(None))

    assert einzeilig(app.anmeldung_meldung.text).startswith("Bitte Server (mit http://) und Zugangsschlüssel")


def test_anmelden_mit_unbekanntem_schluessel(heimat, monkeypatch):
    def anmelden(db, url, schluessel):
        raise ServerFehler(401, "Ungültiges Token")

    monkeypatch.setattr(verwaltung, "anmelden", anmelden)
    app = neue_app()
    app.server_eingabe.value, app.schluessel_eingabe.value = "http://server", "falsch"

    asyncio.run(app.anmelden(None))

    assert einzeilig(app.anmeldung_meldung.text).startswith("Zugangsschlüssel unbekannt")
    assert app.anmelden_knopf.enabled
    assert "Willkommen" in texte_der_ansicht(app)


def test_abmelden_und_mit_schluessel_zurueck(mit_sammlungen, server, monkeypatch):
    """Abmelden löscht das Gerät; mit dem Schlüssel ist man wieder derselbe Nutzer."""
    app = mit_sammlungen
    app.profil_zeigen()
    app.schluessel_zeigen(None)
    schluessel = app.schluessel_feld.value
    antworten(app, True)
    asyncio.run(app.abmelden(None))
    aufrufe = []

    def anmelden(db, url, s):
        aufrufe.append((url, s))
        db.anmelden(url, ANNA, s)
        return ANNA

    monkeypatch.setattr(verwaltung, "anmelden", anmelden)
    app.server_eingabe.value, app.schluessel_eingabe.value = "http://server/", f" {schluessel} "
    asyncio.run(app.anmelden(None))

    assert aufrufe == [("http://server", "geheim")]          # Adresse und Schlüssel bereinigt
    assert app.db.nutzer_id() == ANNA
    assert "Meine Sammlungen" in texte_der_ansicht(app)
    assert server["aufrufe"] == 1                             # gleich abgeglichen (holt die Daten)


def test_einladen_steht_ueber_der_liste(mit_sammlungen, verwaltung_fake):
    """Befund B1: Die Tastatur verdeckt die untere Bildschirmhälfte, und Toga
    schiebt Inhalte nicht nach oben. Das Eingabefeld muss deshalb oben stehen."""
    app = mit_sammlungen
    app.sammlung_zeigen(FAMILIE.id)
    asyncio.run(app.mitglieder_zeigen(None))

    kinder = app.main_window.content.children
    zeile_einladen = next(i for i, w in enumerate(kinder) if app.einladen_eingabe in getattr(w, "children", []))
    assert zeile_einladen < kinder.index(app.mitglieder_liste)
