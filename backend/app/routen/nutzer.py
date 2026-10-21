"""Endpunkte rund um den eigenen Nutzer: registrieren, eigene Daten abrufen."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, status
from pydantic import BaseModel, StringConstraints

from app.auth import AktuellerNutzer, neues_token, token_hash
from app.db import transaktion

router = APIRouter(tags=["Nutzer"])

# Leerzeichen am Rand werden entfernt, BEVOR die Länge geprüft wird.
# "   " ist damit leer und wird mit 422 abgelehnt.
Anzeigename = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)
]


class Registrierung(BaseModel):
    anzeigename: Anzeigename


class Nutzer(BaseModel):
    id: UUID
    anzeigename: str


class NeuerNutzer(Nutzer):
    token: str


@router.post("/nutzer", status_code=status.HTTP_201_CREATED, response_model=NeuerNutzer)
def registrieren(daten: Registrierung):
    """Legt einen Nutzer an. Das Token wird nur in dieser Antwort angezeigt."""
    token = neues_token()
    # Nutzer und Token-Hash legt die Funktion nutzer_registrieren in einem
    # Schritt an (Migration 0003); app_user darf beide Tabellen nicht direkt
    # beschreiben.
    with transaktion() as conn:
        nutzer_id = conn.execute(
            "SELECT nutzer_registrieren(%s, %s)",
            (daten.anzeigename, token_hash(token)),
        ).fetchone()[0]
    return NeuerNutzer(id=nutzer_id, anzeigename=daten.anzeigename, token=token)


@router.get("/ich", response_model=Nutzer)
def ich(nutzer_id: AktuellerNutzer):
    """Eigene ID und Anzeigename. Die ID gibt man weiter, um eingeladen zu werden."""
    with transaktion(nutzer_id) as conn:
        id_, anzeigename = conn.execute(
            "SELECT id, anzeigename FROM nutzer WHERE id = %s", (nutzer_id,)
        ).fetchone()
    return Nutzer(id=id_, anzeigename=anzeigename)
