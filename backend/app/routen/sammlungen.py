"""HTTP-Endpunkte für Sammlungen und ihre Mitglieder."""

from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Response, status
from pydantic import BaseModel, Field, StringConstraints

from app import sammlungen as logik
from app.auth import AktuellerNutzer
from app.db import transaktion
from app.sammlungen import Mitglied, Sammlung

router = APIRouter(prefix="/sammlungen", tags=["Sammlungen"])

# Sammelkriterium = mittlerer Teil des Kennzeichens: 1-2 Buchstaben.
# Eingabe " ab " wird zu "AB". Pydantic prüft das Muster VOR der Umwandlung in
# Großbuchstaben, deshalb erlaubt das Muster hier auch Kleinbuchstaben.
Kriterium = Annotated[
    str,
    StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z]{1,2}$"),
]
Bezeichnung = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]


class NeueSammlung(BaseModel):
    # Die App erzeugt die ID offline selbst und schickt sie mit. Fehlt sie,
    # vergibt der Server eine.
    id: UUID = Field(default_factory=uuid4)
    kriterium: Kriterium
    bezeichnung: Bezeichnung


class Einladung(BaseModel):
    nutzer_id: UUID


# --- Sammlungen ----------------------------------------------------------------

@router.post("", status_code=status.HTTP_201_CREATED, response_model=Sammlung)
def anlegen(daten: NeueSammlung, nutzer_id: AktuellerNutzer, response: Response):
    """Sammlung anlegen; der Ersteller wird automatisch Mitglied.

    201 = neu angelegt, 200 = gab es schon (gleiche ID, gleicher Ersteller),
    409 = ID gehört zu einer fremden Sammlung.
    """
    with transaktion(nutzer_id) as conn:
        sammlung, neu = logik.sammlung_anlegen(
            conn, nutzer_id, daten.id, daten.kriterium, daten.bezeichnung
        )
    if not neu:
        response.status_code = status.HTTP_200_OK
    return sammlung


@router.get("", response_model=list[Sammlung])
def auflisten(nutzer_id: AktuellerNutzer):
    """Alle Sammlungen, in denen man Mitglied ist."""
    with transaktion(nutzer_id) as conn:
        return logik.eigene_sammlungen(conn, nutzer_id)


@router.delete("/{sammlung_id}", status_code=status.HTTP_204_NO_CONTENT)
def loeschen(sammlung_id: UUID, nutzer_id: AktuellerNutzer):
    """Sammlung löschen. Nur der Ersteller (sonst 403)."""
    with transaktion(nutzer_id) as conn:
        logik.sammlung_loeschen(conn, nutzer_id, sammlung_id)


# --- Mitglieder ----------------------------------------------------------------

@router.get("/{sammlung_id}/mitglieder", response_model=list[Mitglied])
def mitglieder(sammlung_id: UUID, nutzer_id: AktuellerNutzer):
    """Mitglieder der Sammlung. Für Nicht-Mitglieder: 404."""
    with transaktion(nutzer_id) as conn:
        return logik.mitglieder(conn, nutzer_id, sammlung_id)


@router.post("/{sammlung_id}/mitglieder", response_model=list[Mitglied])
def einladen(sammlung_id: UUID, einladung: Einladung, nutzer_id: AktuellerNutzer):
    """Nutzer über seine ID aufnehmen; er ist sofort Mitglied. Antwort: neue Mitgliederliste."""
    with transaktion(nutzer_id) as conn:
        logik.einladen(conn, nutzer_id, sammlung_id, einladung.nutzer_id)
        return logik.mitglieder(conn, nutzer_id, sammlung_id)


@router.delete(
    "/{sammlung_id}/mitglieder/{mitglied_id}", status_code=status.HTTP_204_NO_CONTENT
)
def mitgliedschaft_beenden(sammlung_id: UUID, mitglied_id: UUID, nutzer_id: AktuellerNutzer):
    """Eigene ID = Austritt (nicht für den Ersteller, 409).
    Fremde ID = Entfernen (nur der Ersteller, sonst 403)."""
    with transaktion(nutzer_id) as conn:
        logik.mitgliedschaft_beenden(conn, nutzer_id, sammlung_id, mitglied_id)
