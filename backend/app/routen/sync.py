"""HTTP-Endpunkte für den Abgleich (Abschnitt 4.3.2)."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter
from pydantic import AwareDatetime, BaseModel, Field

from app import sync
from app.auth import AktuellerNutzer
from app.db import transaktion
from app.eintraege import Eintrag
from app.sammlungen import Sammlung

router = APIRouter(prefix="/sync", tags=["Abgleich"])


class Operation(BaseModel):
    op_id: str = Field(min_length=1, max_length=64)
    art: Literal["sammlung_anlegen", "erfassen", "loeschen"]
    sammlung_id: UUID
    zeitpunkt: AwareDatetime  # mit Zeitzone, sonst wäre der Vergleich mehrdeutig
    kennzeichen: str | None = None
    kriterium: str | None = None
    bezeichnung: str | None = None
    erfassungen: list[UUID] | None = Field(default=None, max_length=1000)  # nur bei loeschen


class PushAnfrage(BaseModel):
    operationen: list[Operation] = Field(max_length=1000)


class Ergebnis(BaseModel):
    op_id: str
    status: Literal["angenommen", "abgelehnt"]
    grund: str | None = None


class PushAntwort(BaseModel):
    ergebnisse: list[Ergebnis]


class PullAnfrage(BaseModel):
    seit: AwareDatetime | None = None             # Stand X; leer = alles
    bekannte_sammlungen: list[UUID] = []          # Sammlungen, die das Gerät schon hat


class PullAntwort(BaseModel):
    stand: datetime
    vollstaendig: bool
    sammlungen: list[Sammlung]
    eintraege: list[Eintrag]


@router.post("/push", response_model=PushAntwort)
def push(anfrage: PushAnfrage, nutzer_id: AktuellerNutzer):
    """Operationen des Geräts anwenden; Antwort je Operation angenommen/abgelehnt."""
    operationen = [sync.OperationIn(**op.model_dump()) for op in anfrage.operationen]
    with transaktion(nutzer_id) as conn:
        ergebnisse = sync.push(conn, nutzer_id, operationen)
    return PushAntwort(ergebnisse=[Ergebnis(**vars(e)) for e in ergebnisse])


@router.post("/pull", response_model=PullAntwort)
def pull(anfrage: PullAnfrage, nutzer_id: AktuellerNutzer):
    """Eigene Sammlungen und geänderte Einträge seit Stand X.

    POST statt GET, weil die Liste der bekannten Sammlungen mitgeschickt wird.
    """
    with transaktion(nutzer_id) as conn:
        ergebnis = sync.pull(conn, nutzer_id, anfrage.seit, anfrage.bekannte_sammlungen)
    return PullAntwort(**vars(ergebnis))
