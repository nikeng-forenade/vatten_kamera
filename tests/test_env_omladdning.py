"""En installning som sparas i granssnittet ska galla utan omstart.

Granssnittet skriver .env medan tjansten kor. Forut lastes filen bara nar
config-modulen laddades, sa en andrad enhet eller troskel gallde forst efter en
omstart - fast granssnittet sa "fran nasta lasning".
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import config


@pytest.fixture
def egen_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Pekar config mot en egen .env, och lagger tillbaka den riktiga efterat."""
    fil = tmp_path / ".env"
    monkeypatch.setattr(config, "ENV_FIL", fil)
    yield fil
    monkeypatch.undo()
    config.las_env()


def test_en_andrad_installning_galler_vid_nasta_load_config(egen_env: Path) -> None:
    egen_env.write_text("UNIT=\nEVERY_MINUTES=10\n", encoding="utf-8")
    assert config.load_config().mqtt.unit == ""

    # Granssnittet sparar - tjansten kor vidare, ingen omstart.
    egen_env.write_text("UNIT=l\nEVERY_MINUTES=5\n", encoding="utf-8")
    cfg = config.load_config()
    assert cfg.mqtt.unit == "l"
    assert cfg.run.every_minutes == 5


def test_en_borttagen_rad_far_sitt_standardvarde(egen_env: Path) -> None:
    egen_env.write_text("FLOW_UNIT=m3/h\n", encoding="utf-8")
    assert config.load_config().run.flow_unit == "m3/h"

    egen_env.write_text("", encoding="utf-8")
    assert config.load_config().run.flow_unit == "l/h"


def test_omgivningen_vinner_over_filen(egen_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Det systemd eller skalet satt ska inte skrivas over av .env."""
    monkeypatch.setenv("VK_TEST_FRAN_OMGIVNINGEN", "skalet")
    monkeypatch.setattr(config, "_FRAN_OMGIVNINGEN", frozenset({"VK_TEST_FRAN_OMGIVNINGEN"}))
    egen_env.write_text("VK_TEST_FRAN_OMGIVNINGEN=filen\n", encoding="utf-8")

    config.las_env()

    assert os.environ["VK_TEST_FRAN_OMGIVNINGEN"] == "skalet"


def test_en_fil_som_saknas_tar_inte_bort_nagot_fran_omgivningen(egen_env: Path) -> None:
    assert not egen_env.exists()
    config.las_env()  # far inte kasta
    assert "PATH" in os.environ
