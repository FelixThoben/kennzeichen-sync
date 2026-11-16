"""Hilfsklasse für Tests, die das Client-Paket gegen den echten Server laufen lassen."""

from kennzeichen_client import sync


class ApiVerbindung:
    """Steht anstelle von sync.Verbindung und schickt die Anfragen an den
    FastAPI-TestClient statt übers Netz. Gleiche Schnittstelle: anfrage() und post()."""

    def __init__(self, client, token):
        self.client = client
        self.token = token

    def anfrage(self, methode, pfad, daten=None):
        kopf = {} if self.token is None else {"Authorization": f"Bearer {self.token}"}
        antwort = self.client.request(methode, pfad, json=daten, headers=kopf)
        if antwort.status_code >= 400:
            try:
                meldung = antwort.json().get("detail", antwort.text)
            except ValueError:
                meldung = antwort.text
            raise sync.ServerFehler(antwort.status_code, str(meldung))
        return antwort.json() if antwort.content else None

    def post(self, pfad, daten):
        return self.anfrage("POST", pfad, daten)
