"""Einfache Token-Anmeldung für den Prototyp.

Bewusst keine vollwertige Authentifizierung (kein Passwort, kein Ablauf der
Tokens, keine Anmeldung auf weiteren Geräten) -> Abgrenzung in Abschnitt 1.3.
"""

import hashlib
import secrets
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.db import transaktion

# Liest den Header "Authorization: Bearer <token>". auto_error=False: Fehlt der
# Header, bekommen wir None und entscheiden selbst, welche Antwort kommt.
_bearer = HTTPBearer(auto_error=False)


def neues_token() -> str:
    """Kryptografisch sicherer Zufallswert, 32 Byte -> 43 Zeichen."""
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> bytes:
    """Nur dieser Hash wird gespeichert, nie das Token selbst."""
    return hashlib.sha256(token.encode()).digest()


def _nicht_angemeldet(meldung: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=meldung,
        headers={"WWW-Authenticate": "Bearer"},
    )


def aktueller_nutzer(
    anmeldung: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> UUID:
    """Dependency: ermittelt aus dem Token, wer die Anfrage stellt."""
    if anmeldung is None:
        raise _nicht_angemeldet("Anmeldung erforderlich")

    # app_user darf die Tabelle zugang nicht lesen. Die Funktion nutzer_zu_token
    # (Migration 0003) liefert zu einem Hash genau eine Nutzer-ID oder NULL.
    with transaktion() as conn:
        nutzer_id = conn.execute(
            "SELECT nutzer_zu_token(%s)", (token_hash(anmeldung.credentials),)
        ).fetchone()[0]

    if nutzer_id is None:
        raise _nicht_angemeldet("Ungültiges Token")
    return nutzer_id


# Kurzform für Endpunkte: def endpunkt(nutzer_id: AktuellerNutzer)
AktuellerNutzer = Annotated[UUID, Depends(aktueller_nutzer)]
