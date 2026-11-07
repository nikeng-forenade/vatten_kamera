"""Tester for spolningarna: att de syns och att de raknas en gang var.

Tva bevis pa en spolning finns i bilderna:

* Displayens **spolningssida** under tiden - ett streck i den andra
  sifferpositionen, matt 2026-11-07 (`1 2 . - 0 6`). Da pagar spolningen, och
  vardet finns inte att lasa.
* **Vardehoppet** efterat - vardet ar liter kvar innan spolning, sa det hoppar
  upp igen nar pumpen har spolat (t.ex. 0.05 -> 1.22).

Bada maste ge en spolning, inte tva.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

import spolningar
from display_reader import Reading
from segments import DecodeResult


def cell(char: str, *, confidence: float = 0.9, segments: dict[str, float] | None = None) -> DecodeResult:
    return DecodeResult(
        char=char,
        confidence=confidence,
        error=0.0,
        second_error=1.0,
        segment_values=segments or {},
    )


def reading(*, digits: list[DecodeResult], value: str = "") -> Reading:
    return Reading(value=value, confidence=0.0, digits=digits, timestamp=0.0, boxes=[])


def spolningssida() -> Reading:
    """Displayens sida under spolningen: streck i position 2, siffror efter."""
    return reading(
        value="--06",
        digits=[
            cell("-", confidence=0.0, segments={"a": 0.06, "b": 0.42, "e": 0.68, "g": 1.0}),
            cell("-", confidence=0.90, segments={"a": 0.05, "g": 1.0}),
            cell("0", confidence=0.21, segments={"a": 0.99, "e": 0.99, "c": 0.99}),
            cell("6", confidence=0.18, segments={"a": 0.99, "e": 0.96, "c": 0.99}),
        ],
    )


def vardesida() -> Reading:
    return reading(
        value="024",
        digits=[
            cell(" ", confidence=0.9, segments={}),
            cell("0", confidence=0.8, segments={}),
            cell("2", confidence=0.8, segments={}),
            cell("4", confidence=0.8, segments={}),
        ],
    )


def klocka() -> Reading:
    return reading(
        value="1140",
        digits=[cell("1"), cell("1"), cell("4"), cell("0")],
    )


# --- Sidan ------------------------------------------------------------------


def test_strecket_i_andra_positionen_ar_spolning() -> None:
    assert spolningar.ar_spolning(spolningssida()) is True


def test_vardesidan_och_klockan_ar_inte_spolning() -> None:
    assert spolningar.ar_spolning(vardesida()) is False
    assert spolningar.ar_spolning(klocka()) is False


def test_en_tonande_siffra_ar_inte_ett_streck() -> None:
    """En siffra som tonar ut kan bli '-' - men da lyser flera segment."""
    toning = reading(
        value="",
        digits=[
            cell(" "),
            cell(
                "-",
                confidence=0.6,
                segments={"a": 0.65, "b": 0.70, "g": 0.95, "e": 0.55, "d": 0.50},
            ),
            cell("0"),
            cell("6"),
        ],
    )

    assert spolningar.ar_spolning(toning) is False


def test_ett_streck_utan_segmentmatning_far_confidensen_avgora() -> None:
    """Utan segmentmatning far confidensen avgora - ett sakert streck ar ett streck."""
    sakert = reading(value="", digits=[cell(" "), cell("-", confidence=0.9), cell("0"), cell("6")])
    osakert = reading(value="", digits=[cell(" "), cell("-", confidence=0.2), cell("0"), cell("6")])

    assert spolningar.ar_spolning(sakert) is True
    assert spolningar.ar_spolning(osakert) is False


# --- Bokforingen ------------------------------------------------------------


def test_sidan_bokfors_som_en_spolning(tmp_path: Path) -> None:
    fil = tmp_path / "spolningar.jsonl"

    info = spolningar.registrera(
        {"read_at": "2026-11-07T10:00:00", "numeric": None},
        spolning=True,
        path=fil,
        historik=[],
    )

    assert info["ny"] is True
    assert info["spolning"] is True
    assert info["spolningar_totalt"] == 1
    rader = spolningar.read(path=fil)
    assert len(rader) == 1
    assert rader[0]["kalla"] == "sida"


def test_sidan_bokfors_bara_en_gang_per_spolning(tmp_path: Path) -> None:
    fil = tmp_path / "spolningar.jsonl"

    for minut in (0, 10, 20):
        info = spolningar.registrera(
            {"read_at": f"2026-11-07T10:{minut:02d}:00", "numeric": None},
            spolning=True,
            path=fil,
            historik=[],
            nu=datetime(2026, 11, 7, 10, minut),
        )

    assert info["ny"] is False
    assert info["spolningar_totalt"] == 1


def test_vardehoppet_ar_en_spolning(tmp_path: Path) -> None:
    fil = tmp_path / "spolningar.jsonl"
    historik = [{"read_at": "2026-11-07T09:50:00", "numeric": 0.05}]

    info = spolningar.registrera(
        {"read_at": "2026-11-07T10:00:00", "numeric": 1.22},
        spolning=False,
        path=fil,
        historik=historik,
        nu=datetime(2026, 11, 7, 10, 0),
    )

    assert info["ny"] is True
    rad = spolningar.read(path=fil)[0]
    assert rad["kalla"] == "hopp"
    assert rad["fore"] == 0.05
    assert rad["efter"] == 1.22


def test_ett_litet_hopp_ar_ingen_spolning(tmp_path: Path) -> None:
    """Ett par hundradelar ar en fellasning - en riktig spolning ar minst en halv."""
    fil = tmp_path / "spolningar.jsonl"
    historik = [{"read_at": "2026-11-07T09:50:00", "numeric": 0.53}]

    info = spolningar.registrera(
        {"read_at": "2026-11-07T10:00:00", "numeric": 0.56},
        spolning=False,
        path=fil,
        historik=historik,
    )

    assert info["ny"] is False
    assert spolningar.read(path=fil) == []


def test_ett_sjunkande_varde_ar_ingen_spolning(tmp_path: Path) -> None:
    fil = tmp_path / "spolningar.jsonl"
    historik = [{"read_at": "2026-11-07T09:50:00", "numeric": 1.22}]

    info = spolningar.registrera(
        {"read_at": "2026-11-07T10:00:00", "numeric": 0.24},
        spolning=False,
        path=fil,
        historik=historik,
    )

    assert info["ny"] is False


def test_sidan_och_hoppet_ar_samma_spolning(tmp_path: Path) -> None:
    """Sidan syns under spolningen, hoppet kommer efterat - det ar en spolning."""
    fil = tmp_path / "spolningar.jsonl"

    spolningar.registrera(
        {"read_at": "2026-11-07T10:00:00", "numeric": None},
        spolning=True,
        path=fil,
        historik=[],
        nu=datetime(2026, 11, 7, 10, 0),
    )
    info = spolningar.registrera(
        {"read_at": "2026-11-07T10:20:00", "numeric": 1.22},
        spolning=False,
        path=fil,
        historik=[{"read_at": "2026-11-07T09:50:00", "numeric": 0.05}],
        nu=datetime(2026, 11, 7, 10, 20),
    )

    assert info["ny"] is False
    assert info["spolningar_totalt"] == 1


def test_en_ny_spolning_bokfors_efter_dedup_fonstret(tmp_path: Path) -> None:
    fil = tmp_path / "spolningar.jsonl"

    spolningar.registrera(
        {"read_at": "2026-11-07T10:00:00", "numeric": None},
        spolning=True,
        path=fil,
        historik=[],
        nu=datetime(2026, 11, 7, 10, 0),
    )
    info = spolningar.registrera(
        {"read_at": "2026-11-08T10:00:00", "numeric": 1.22},
        spolning=False,
        path=fil,
        historik=[{"read_at": "2026-11-08T09:50:00", "numeric": 0.05}],
        nu=datetime(2026, 11, 8, 10, 0),
    )

    assert info["ny"] is True
    assert info["spolningar_totalt"] == 2


def test_sammanfattningen_raknar_idag(tmp_path: Path) -> None:
    fil = tmp_path / "spolningar.jsonl"
    fil.write_text(
        json.dumps({"tid": "2026-11-06T10:00:00", "kalla": "hopp"}) + "\n"
        + json.dumps({"tid": "2026-11-07T10:00:00", "kalla": "sida"}) + "\n"
        + json.dumps({"tid": "2026-11-07T22:00:00", "kalla": "hopp"}) + "\n",
        encoding="utf-8",
    )

    info = spolningar.sammanfatta(path=fil, nu=datetime(2026, 11, 7, 23, 0))

    assert info["spolningar_totalt"] == 3
    assert info["spolningar_idag"] == 2
    assert info["senaste_spolning"] == "2026-11-07T22:00:00"


def test_trasig_rad_hoppas_over(tmp_path: Path) -> None:
    fil = tmp_path / "spolningar.jsonl"
    fil.write_text("{trasigt\n" + json.dumps({"tid": "2026-11-07T10:00:00"}) + "\n", encoding="utf-8")

    assert len(spolningar.read(path=fil)) == 1


def test_spolningstexten_sager_att_det_pagar() -> None:
    text = spolningar.spolningstext({"spolning": True, "senaste_spolning": "2026-11-07T10:00:00"})

    assert "spolning" in text.lower()


def test_en_sida_som_star_kvar_raknas_inte_om(tmp_path: Path) -> None:
    """Star displayen kvar pa spolningssidan raknas det inte som en ny var 6:e timme."""
    fil = tmp_path / "spolningar.jsonl"

    spolningar.registrera(
        {"read_at": "2026-11-07T10:00:00", "numeric": None},
        spolning=True,
        path=fil,
        historik=[],
        nu=datetime(2026, 11, 7, 10, 0),
    )
    info = spolningar.registrera(
        {"read_at": "2026-11-07T20:00:00", "numeric": None},
        spolning=True,
        path=fil,
        # Inget varde har last mellan 10 och 20 - det ar samma spolning.
        historik=[{"read_at": "2026-11-07T09:50:00", "numeric": 0.05}],
        nu=datetime(2026, 11, 7, 20, 0),
    )

    assert info["ny"] is False
    assert info["spolningar_totalt"] == 1


def test_ett_varde_emellan_oppnar_for_en_ny_spolning(tmp_path: Path) -> None:
    fil = tmp_path / "spolningar.jsonl"

    spolningar.registrera(
        {"read_at": "2026-11-07T10:00:00", "numeric": None},
        spolning=True,
        path=fil,
        historik=[],
        nu=datetime(2026, 11, 7, 10, 0),
    )
    info = spolningar.registrera(
        {"read_at": "2026-11-08T10:00:00", "numeric": None},
        spolning=True,
        path=fil,
        historik=[
            {"read_at": "2026-11-07T10:30:00", "numeric": 1.22},
            {"read_at": "2026-11-08T09:50:00", "numeric": 0.05},
        ],
        nu=datetime(2026, 11, 8, 10, 0),
    )

    assert info["ny"] is True
    assert info["spolningar_totalt"] == 2
