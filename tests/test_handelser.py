"""Tester for handelsen i Home Assistant nar en spolning ar klar.

Modulen har inga beroenden till HA och laddas direkt fran filen - paketet
custom_components.vatten_kamera skulle annars dra in homeassistant.
"""

from __future__ import annotations

import importlib.util
from datetime import datetime
from pathlib import Path

import spolningar

FIL = Path(__file__).resolve().parent.parent / "custom_components" / "vatten_kamera" / "handelser.py"
_spec = importlib.util.spec_from_file_location("vk_handelser", FIL)
handelser = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(handelser)  # type: ignore[union-attr]


def payload(klar: str | None, **extra: object) -> dict:
    post = {"tid": "2026-12-23T13:55:16", "klar": klar, "kalla": "sida", "fore": 0.0,
            "efter": 1.19, "minuter": 42.0, "text": "✅ Spolningen är klar — 14:37"}
    return {"senaste_klar": post if klar else None, "unit": "l", "spolningar_totalt": 14,
            "spolningar_idag": 1, **extra}


def test_forsta_hamtningen_skickar_ingen_handelse() -> None:
    """Efter en omstart av HA vet vi inte om spolningen redan meddelats."""
    vakt = handelser.SpolningsVakt()

    assert vakt.ny(payload("2026-12-23T14:37:00")) is None
    assert vakt.ny(payload("2026-12-23T14:37:00")) is None


def test_en_ny_klar_spolning_ger_en_handelse_en_gang() -> None:
    vakt = handelser.SpolningsVakt()
    vakt.ny(payload(None))

    data = vakt.ny(payload("2026-12-23T14:37:00"), bild_url="http://vk:8099/api/frames/x.jpg")

    assert data is not None
    assert data["klar"] == "2026-12-23T14:37:00"
    assert data["fore"] == 0.0 and data["efter"] == 1.19
    assert data["text"].startswith("✅ Spolningen är klar")
    assert data["bild_url"] == "http://vk:8099/api/frames/x.jpg"
    assert data["enhet"] == "l"
    assert vakt.ny(payload("2026-12-23T14:37:00")) is None, "samma spolning en gang"


def test_nasta_spolning_ger_en_ny_handelse() -> None:
    vakt = handelser.SpolningsVakt()
    vakt.ny(payload("2026-12-19T13:20:00"))

    assert vakt.ny(payload("2026-12-23T14:37:00")) is not None


def test_en_aldre_tjanst_utan_falt_ger_ingen_handelse() -> None:
    vakt = handelser.SpolningsVakt()
    vakt.ny({})

    assert vakt.ny({"spolningar_totalt": 3}) is None


def test_sammanfattningen_har_senaste_klara_spolningen() -> None:
    rader = [
        {"tid": "2026-12-19T12:32:56", "kalla": "sida"},
        {"tid": "2026-12-23T13:55:16", "kalla": "sida", "klar": "2026-12-23T14:37:00",
         "fore": 0.0, "efter": 1.19, "minuter": 41.7, "notis": "skickad"},
    ]

    info = spolningar.sammanfatta(rader=rader, nu=datetime(2026, 12, 23, 15, 0))

    assert info["senaste_klar"] == {
        "tid": "2026-12-23T13:55:16", "klar": "2026-12-23T14:37:00", "kalla": "sida",
        "fore": 0.0, "efter": 1.19, "minuter": 41.7,
    }


def test_ingen_klar_spolning_an() -> None:
    info = spolningar.sammanfatta(rader=[{"tid": "2026-12-19T12:32:56", "kalla": "sida"}])

    assert info["senaste_klar"] is None
