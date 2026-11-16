"""Die App-Tests laufen mit Togas Test-Backend (toga_dummy) ohne Bildschirm.

So lassen sich Ansichten und Abläufe prüfen, auch ohne Mac oder Simulator.
"""

import os

# Muss gesetzt sein, bevor toga importiert wird.
os.environ["TOGA_BACKEND"] = "toga_dummy"

import pytest  # noqa: E402


@pytest.fixture
def heimat(tmp_path, monkeypatch):
    """Eigenes Home-Verzeichnis, damit jede App ihre Daten in tmp_path ablegt."""
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path
