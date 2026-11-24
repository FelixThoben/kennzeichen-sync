from datetime import datetime, timezone

from kennzeichen_app import texte
from kennzeichen_client.aktionen import Erfasst
from kennzeichen_client.kennzeichen import UngueltigesKennzeichen
from kennzeichen_client.modell import Eintrag, Erfassung, Sammlung
from kennzeichen_client.sync import Abgleich, PullBericht, PushBericht, ServerFehler, VerbindungsFehler
from kennzeichen_client.zuordnung import KeinePassendeSammlung

T = datetime(2026, 11, 12, 9, 42, tzinfo=timezone.utc)
ANNA, BEN = "a", "b"
FAMILIE = Sammlung("s1", "AB", "Familie", ANNA)
UNI = Sammlung("s2", "AB", "Uni", ANNA)


def test_sammlung_zeile():
    assert texte.sammlung_zeile(FAMILIE, 1)["subtitle"] == "Kriterium AB · 1 Kennzeichen"
    assert texte.sammlung_zeile(FAMILIE, 3)["subtitle"] == "Kriterium AB · 3 Kennzeichen"


def test_eintrag_zeile_nennt_ersten_und_weitere():
    e = Eintrag("s1", "D AB 1", (Erfassung("x", T, BEN), Erfassung("y", T.replace(hour=10), ANNA),
                                 Erfassung("z", T, "c", entfernt=True)))

    zeile = texte.eintrag_zeile(e, eigene_id=ANNA, namen={BEN: "Ben"})

    assert zeile["title"] == "D AB 1"
    assert zeile["subtitle"].startswith("von Ben am ")
    assert zeile["subtitle"].endswith("(+1)")            # die entfernte zählt nicht


def test_eigene_erfassung_heisst_dir_unbekannte_person_mitglied():
    e = Eintrag("s1", "D AB 1", (Erfassung("x", T, ANNA),))
    assert texte.eintrag_zeile(e, ANNA, {})["subtitle"].startswith("von dir")
    assert texte.eintrag_zeile(e, BEN, {})["subtitle"].startswith("von einem Mitglied")


def test_suche():
    eintraege = [Eintrag("s1", k) for k in ["D AB 1", "D AB 12", "K AB 3"]]
    assert [e.kennzeichen for e in texte.gefiltert(eintraege, "d-ab 1")] == ["D AB 1", "D AB 12"]


def test_erfasst_meldung():
    ergebnisse = [Erfasst(Eintrag("s1", "D AB 1"), True), Erfasst(Eintrag("s2", "D AB 1"), False)]

    meldung = texte.erfasst_meldung("D AB 1", ergebnisse, {"s1": FAMILIE, "s2": UNI})

    assert meldung == "D AB 1: erfasst in Familie; schon von dir erfasst in Uni"


def test_status():
    assert texte.status(0, None).startswith("Alles abgeglichen · zuletzt nie")
    assert texte.status(1, T).startswith("1 Änderung ausstehend")
    assert texte.status(3, T, offline=True) == "3 Änderungen ausstehend · offline"


def test_abgleich_meldung_nennt_gruende():
    op = object()
    abgleich = Abgleich(PushBericht(2, [(op, "schon_erfasst")]), PullBericht(False, 0, ["s9"], []))

    meldung = texte.abgleich_meldung(abgleich)

    assert "2 gesendet" in meldung and "schon von dir erfasst" in meldung and "1 neue Sammlung" in meldung


def test_fehlertexte():
    assert "Keine passende" in texte.fehler(KeinePassendeSammlung())
    assert "Ungültiges Kennzeichen" in texte.fehler(UngueltigesKennzeichen())
    assert "nicht erreichbar" in texte.fehler(VerbindungsFehler())
    assert "Ersteller" in texte.fehler(ServerFehler(403))
    assert texte.fehler(ServerFehler(409, "Der Ersteller kann nicht austreten")) == "Der Ersteller kann nicht austreten"


def test_leer_hinweis():
    assert texte.leer_hinweis(0, 0).startswith("Noch keine")
    assert texte.leer_hinweis(3, 0).startswith("Kein Kennzeichen")
    assert texte.leer_hinweis(3, 1) == ""


def test_mitglied_zeile():
    from kennzeichen_client.modell import Mitglied

    assert texte.mitglied_zeile(Mitglied(ANNA, "Anna", True), ANNA)["title"] == "Anna (du)"
    zeile = texte.mitglied_zeile(Mitglied(BEN, "Ben"), ANNA)
    assert (zeile["title"], zeile["subtitle"], zeile["nutzer_id"]) == ("Ben", "Mitglied", BEN)


def test_nutzer_id():
    assert texte.nutzer_id(" 0000000A-0000-0000-0000-000000000000 ") == "0000000a-0000-0000-0000-000000000000"
    assert texte.nutzer_id("Anna") is None
    assert texte.nutzer_id("") is None


def test_server_url():
    assert texte.server_url(" http://192.168.0.5:8000/ ") == "http://192.168.0.5:8000"
    assert texte.server_url("https://kennzeichen.example.de") == "https://kennzeichen.example.de"
    assert texte.server_url("192.168.0.5:8000") is None
    assert texte.server_url("ftp://x") is None
    assert texte.server_url("http://") is None


def test_geloescht_meldung():
    assert texte.geloescht_meldung("D AB 1", FAMILIE) == "D AB 1 gelöscht (nur in Familie)."


def test_umbrechen():
    text = texte.umbrechen("Deine Nutzer-ID. Wer dich einladen will, braucht sie. Lange drücken.", 20)
    assert all(len(z) <= 20 for z in text.split("\n"))
    assert " ".join(text.split()) == "Deine Nutzer-ID. Wer dich einladen will, braucht sie. Lange drücken."
    assert texte.umbrechen("Erster Absatz.\nZweiter.", 40) == "Erster Absatz.\nZweiter."   # Absätze bleiben
    assert texte.umbrechen("") == ""


def test_anmelde_fehler():
    assert texte.anmelde_fehler(ServerFehler(401)).startswith("Zugangsschlüssel unbekannt")
    assert texte.anmelde_fehler(VerbindungsFehler("x")) == texte.fehler(VerbindungsFehler("x"))
