import pytest

from kennzeichen_client.lokale_db import LokaleDatenbank


@pytest.fixture
def db(tmp_path):
    """Eine frische lokale Datenbank als Datei in einem temporären Ordner.

    tmp_path stellt pytest bereit; der Ordner ist für jeden Test neu.
    """
    datenbank = LokaleDatenbank(tmp_path / "geraet.sqlite")
    yield datenbank
    datenbank.schliessen()
