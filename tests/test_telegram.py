"""Tester for notisen till Telegram nar en spolning ar klar.

Inget har pratar med Telegram pa riktigt: `requests` byts mot en attrapp som
sparar vad som skulle ha skickats.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import requests

import spolningar
import telegram_notis
from config import TelegramConfig
from pipeline import NightlyRunner, RunSummary

TOKEN = "123456:HEMLIG-token"
CFG = TelegramConfig(token=TOKEN, chat_id="42", enabled=True)


class Svar:
    def __init__(self, status: int = 200, data: dict[str, Any] | None = None) -> None:
        self.status_code = status
        self._data = {"ok": True} if data is None else data

    def json(self) -> dict[str, Any]:
        return self._data


class Telegram:
    """Attrapp for requests.post/get: sparar anropen, svarar som man vill."""

    def __init__(self, *svar: Svar | Exception) -> None:
        self.svar = list(svar)
        self.anrop: list[dict[str, Any]] = []

    def __call__(self, url: str, **kw: Any) -> Svar:
        self.anrop.append({"url": url, "metod": url.rsplit("/", 1)[-1], **kw})
        nasta = self.svar.pop(0) if self.svar else Svar()
        if isinstance(nasta, Exception):
            raise nasta
        return nasta


@pytest.fixture
def telegram(monkeypatch: pytest.MonkeyPatch) -> Telegram:
    attrapp = Telegram()
    monkeypatch.setattr(telegram_notis.requests, "post", attrapp)
    monkeypatch.setattr(telegram_notis.requests, "get", attrapp)
    return attrapp


# --- Texten -----------------------------------------------------------------


def test_texten_for_en_spolning_som_sags_pa_displayen() -> None:
    rad = {
        "tid": "2026-12-23T02:01:00",
        "kalla": "sida",
        "klar": "2026-12-23T02:07:00",
        "fore": 0.12,
        "efter": 1.85,
        "minuter": 6.0,
    }
    info = {"spolningar_totalt": 143, "spolningar_idag": 1}

    text = telegram_notis.spolning_klar_text(
        rad, info, unit="l", nu=datetime(2026, 12, 23, 2, 8)
    )

    assert text == (
        "✅ Spolningen är klar — 02:07\n"
        "Kvar innan nästa: 1,85 l (var 0,12)\n"
        "Pågick ca 6 min\n"
        "Spolning nr 143 · 1 i dag"
    )


def test_texten_for_en_spolning_som_hittades_via_hoppet() -> None:
    rad = {"tid": "2026-12-23T02:20:00", "kalla": "hopp", "klar": "2026-12-23T02:20:00",
           "fore": 0.05, "efter": 1.22}

    text = telegram_notis.spolning_klar_text(rad, {}, nu=datetime(2026, 12, 23, 3, 0))

    assert "Kvar innan nästa: 1,22 (var 0,05)" in text
    assert "i efterhand" in text
    assert "Pågick" not in text


def test_texten_har_datum_nar_spolningen_var_en_annan_dag() -> None:
    rad = {"tid": "2026-12-22T23:50:00", "kalla": "sida", "klar": "2026-12-22T23:58:00"}

    text = telegram_notis.spolning_klar_text(rad, {}, nu=datetime(2026, 12, 23, 0, 10))

    assert text.startswith("✅ Spolningen är klar — 2026-12-22 23:58")


# --- Att skicka -------------------------------------------------------------


def test_skickar_text_utan_bild(telegram: Telegram) -> None:
    ok, _ = telegram_notis.skicka(CFG, "hej")

    assert ok is True
    assert telegram.anrop[0]["metod"] == "sendMessage"
    assert telegram.anrop[0]["data"] == {"chat_id": "42", "text": "hej"}


def test_skickar_bilden_med_texten(telegram: Telegram, tmp_path: Path) -> None:
    bild = tmp_path / "bevis.jpg"
    bild.write_bytes(b"jpeg")

    ok, _ = telegram_notis.skicka(CFG, "hej", bild=bild)

    assert ok is True
    assert [a["metod"] for a in telegram.anrop] == ["sendPhoto"]
    assert telegram.anrop[0]["data"]["caption"] == "hej"


def test_utan_bild_om_den_ar_avstangd(telegram: Telegram, tmp_path: Path) -> None:
    bild = tmp_path / "bevis.jpg"
    bild.write_bytes(b"jpeg")
    utan = TelegramConfig(token=TOKEN, chat_id="42", enabled=True, photo=False)

    telegram_notis.skicka(utan, "hej", bild=bild)

    assert [a["metod"] for a in telegram.anrop] == ["sendMessage"]


def test_texten_skickas_ensam_om_bilden_inte_gar(telegram: Telegram, tmp_path: Path) -> None:
    bild = tmp_path / "bevis.jpg"
    bild.write_bytes(b"jpeg")
    telegram.svar = [Svar(400, {"ok": False, "description": "Bad Request: IMAGE_PROCESS_FAILED"}), Svar()]

    ok, _ = telegram_notis.skicka(CFG, "hej", bild=bild)

    assert ok is True
    assert [a["metod"] for a in telegram.anrop] == ["sendPhoto", "sendMessage"]


def test_token_syns_aldrig_i_feltexten(telegram: Telegram) -> None:
    """requests skriver ut adressen vid natverksfel - och token sitter i den."""
    telegram.svar = [
        requests.ConnectionError(f"Max retries exceeded with url: /bot{TOKEN}/sendMessage")
    ]

    ok, text = telegram_notis.skicka(CFG, "hej")

    assert ok is False
    assert TOKEN not in text
    assert "***" in text


def test_fel_token_ger_ett_begripligt_fel(telegram: Telegram) -> None:
    telegram.svar = [Svar(401, {"ok": False, "description": "Unauthorized"})]

    ok, text = telegram_notis.skicka(CFG, "hej")

    assert ok is False
    assert "token" in text


def test_fel_chatt_ger_ett_begripligt_fel(telegram: Telegram) -> None:
    telegram.svar = [Svar(400, {"ok": False, "description": "Bad Request: chat not found"})]

    ok, text = telegram_notis.skicka(CFG, "hej")

    assert ok is False
    assert "chatt-id" in text


def test_testet_visar_chatt_id_som_saknas(telegram: Telegram) -> None:
    telegram.svar = [
        Svar(200, {"ok": True, "result": [
            {"message": {"chat": {"id": 987, "first_name": "Anna", "type": "private"}}},
        ]})
    ]

    svar = telegram_notis.testa(TelegramConfig(token=TOKEN, chat_id="", enabled=True))

    assert svar["ok"] is False
    assert "987 (Anna)" in svar["text"]
    assert telegram.anrop[0]["metod"] == "getUpdates"


def test_testet_skickar_en_notis(telegram: Telegram) -> None:
    svar = telegram_notis.testa(CFG)

    assert svar["ok"] is True
    assert telegram.anrop[0]["metod"] == "sendMessage"


def test_configured_kraver_token_chatt_och_pa() -> None:
    assert CFG.configured is True
    assert TelegramConfig(token=TOKEN, chat_id="42", enabled=False).configured is False
    assert TelegramConfig(token="", chat_id="42", enabled=True).configured is False


def test_pa_som_standard_nar_token_och_chatt_finns(monkeypatch: pytest.MonkeyPatch) -> None:
    import config

    varden = {"TELEGRAM_BOT_TOKEN": TOKEN, "TELEGRAM_CHAT_ID": "42"}
    monkeypatch.setattr(config, "_get", lambda key, default="": varden.get(key, default))

    assert config.load_config().telegram.configured is True


# --- Nar spolningen ar klar -------------------------------------------------


def _lasning(tid: str, varde: float | None) -> dict[str, Any]:
    return {"read_at": tid, "numeric": varde}


def test_spolningen_blir_klar_vid_forsta_vardet_efter_strecket(tmp_path: Path) -> None:
    fil = tmp_path / "spolningar.jsonl"
    historik = [{"read_at": "2026-12-23T01:55:00", "numeric": 0.12}]

    spolningar.registrera(_lasning("2026-12-23T02:01:00", None), spolning=True,
                          path=fil, historik=historik)
    info = spolningar.registrera(_lasning("2026-12-23T02:07:00", 1.85),
                                 path=fil, historik=historik)

    assert info["klar"] is not None
    rad = spolningar.read(path=fil)[-1]
    assert rad["klar"] == "2026-12-23T02:07:00"
    assert rad["fore"] == 0.12
    assert rad["efter"] == 1.85
    assert rad["minuter"] == 6.0
    assert info["spolningar_totalt"] == 1, "klar ar samma spolning, inte en till"


def test_spolningen_blir_inte_klar_tva_ganger(tmp_path: Path) -> None:
    fil = tmp_path / "spolningar.jsonl"
    historik: list[dict[str, Any]] = []

    spolningar.registrera(_lasning("2026-12-23T02:01:00", None), spolning=True,
                          path=fil, historik=historik)
    spolningar.registrera(_lasning("2026-12-23T02:07:00", 1.85), path=fil, historik=historik)
    historik.append({"read_at": "2026-12-23T02:07:00", "numeric": 1.85})
    info = spolningar.registrera(_lasning("2026-12-23T02:12:00", 1.85), path=fil, historik=historik)

    assert info["klar"] is None
    assert spolningar.read(path=fil)[-1]["klar"] == "2026-12-23T02:07:00"


def test_en_gammal_spolning_avslutas_inte_i_efterhand(tmp_path: Path) -> None:
    """Spolningar fran fore den har versionen saknar `klar`. Har ett varde
    lasts sedan dess var de klara for lange sedan - ingen notis da."""
    fil = tmp_path / "spolningar.jsonl"
    spolningar.write([{"tid": "2026-11-07T10:50:00", "kalla": "sida"}], path=fil)
    historik = [{"read_at": "2026-11-07T11:40:00", "numeric": 1.20}]

    info = spolningar.registrera(_lasning("2026-12-23T10:00:00", 1.10), path=fil,
                                 historik=historik, nu=datetime(2026, 12, 23, 10, 0))

    assert info["klar"] is None
    assert "klar" not in spolningar.read(path=fil)[-1]


def test_hoppet_ar_klart_direkt(tmp_path: Path) -> None:
    fil = tmp_path / "spolningar.jsonl"
    historik = [{"read_at": "2026-12-23T01:00:00", "numeric": 0.05}]

    info = spolningar.registrera(_lasning("2026-12-23T03:00:00", 1.22), path=fil,
                                 historik=historik, nu=datetime(2026, 12, 23, 3, 0))

    assert info["ny"] is True
    assert info["klar"]["kalla"] == "hopp"
    assert spolningar.read(path=fil)[-1]["klar"] == "2026-12-23T03:00:00"


def test_ej_meddelade_hoppar_over_skickade_och_gamla(tmp_path: Path) -> None:
    fil = tmp_path / "spolningar.jsonl"
    spolningar.write(
        [
            {"tid": "2026-12-22T02:00:00", "kalla": "sida", "klar": "2026-12-22T02:06:00"},
            {"tid": "2026-12-23T01:00:00", "kalla": "hopp", "klar": "2026-12-23T01:00:00",
             "notis": "skickad"},
            {"tid": "2026-12-23T02:00:00", "kalla": "sida", "klar": "2026-12-23T02:06:00"},
            {"tid": "2026-12-23T02:30:00", "kalla": "sida"},
        ],
        path=fil,
    )

    kvar = spolningar.ej_meddelade(path=fil, nu=datetime(2026, 12, 23, 2, 10))

    assert [rad["tid"] for rad in kvar] == ["2026-12-23T02:00:00"]


# --- I korningen ------------------------------------------------------------


def _runner(fil: Path, telegram: TelegramConfig) -> NightlyRunner:
    instans = object.__new__(NightlyRunner)
    instans.cfg = SimpleNamespace(
        telegram=telegram,
        mqtt=SimpleNamespace(unit="l"),
        reader=SimpleNamespace(decimals=2),
        flushes_file=fil,
    )
    return instans


def _summary(klar: dict[str, Any] | None, image: str | None = None) -> RunSummary:
    summary = RunSummary(
        version="test", started="", finished="", frames_taken=0, frames_readable=0,
        value="185", numeric=1.85, votes=3, confidence=0.9, lamp_used=False, image=image,
    )
    summary.spolningar = {"klar": klar, "spolningar_totalt": 1, "spolningar_idag": 1}
    return summary


def test_korningen_skickar_notisen_en_gang_med_bild(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fil = tmp_path / "spolningar.jsonl"
    nu = datetime.now().isoformat(timespec="seconds")
    rad = {"tid": nu, "kalla": "sida", "klar": nu, "efter": 1.85}
    spolningar.write([rad], path=fil)
    skickat: list[tuple[str, Any]] = []
    monkeypatch.setattr(
        telegram_notis, "skicka", lambda cfg, text, bild=None: skickat.append((text, bild)) or (True, "skickad")
    )
    instans = _runner(fil, CFG)

    instans._meddela_spolningar(_summary(rad, image="bevis.jpg"), fil)
    instans._meddela_spolningar(_summary(None, image="annan.jpg"), fil)

    assert len(skickat) == 1
    assert skickat[0][1] == "bevis.jpg"
    assert "Spolningen är klar" in skickat[0][0]
    assert spolningar.read(path=fil)[-1]["notis"] == "skickad"


def test_en_notis_som_inte_gick_fram_provas_igen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fil = tmp_path / "spolningar.jsonl"
    nu = datetime.now().isoformat(timespec="seconds")
    rad = {"tid": nu, "kalla": "sida", "klar": nu, "efter": 1.85}
    spolningar.write([rad], path=fil)
    svar = [(False, "Telegram naddes inte"), (True, "skickad")]
    bilder: list[Any] = []

    def skicka(cfg: TelegramConfig, text: str, bild: Any = None) -> tuple[bool, str]:
        bilder.append(bild)
        return svar.pop(0)

    monkeypatch.setattr(telegram_notis, "skicka", skicka)
    instans = _runner(fil, CFG)

    instans._meddela_spolningar(_summary(rad, image="bevis.jpg"), fil)
    assert spolningar.read(path=fil)[-1]["notis"] == "Telegram naddes inte"

    instans._meddela_spolningar(_summary(None, image="annan.jpg"), fil)
    assert spolningar.read(path=fil)[-1]["notis"] == "skickad"
    # Andra forsoket hor inte till sin egen lasning - bilden visar nagot annat.
    assert bilder == ["bevis.jpg", None]


def test_ingen_notis_utan_telegram(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fil = tmp_path / "spolningar.jsonl"
    nu = datetime.now().isoformat(timespec="seconds")
    rad = {"tid": nu, "kalla": "sida", "klar": nu}
    spolningar.write([rad], path=fil)
    monkeypatch.setattr(telegram_notis, "skicka", lambda *a, **kw: pytest.fail("fick inte skicka"))

    _runner(fil, TelegramConfig())._meddela_spolningar(_summary(rad), fil)

    assert "notis" not in spolningar.read(path=fil)[-1]


def test_en_krasch_i_notisen_stoppar_inte_korningen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fil = tmp_path / "spolningar.jsonl"
    nu = datetime.now().isoformat(timespec="seconds")
    spolningar.write([{"tid": nu, "kalla": "sida", "klar": nu}], path=fil)

    def boom(*a: Any, **kw: Any) -> tuple[bool, str]:
        raise RuntimeError("ovantat")

    monkeypatch.setattr(telegram_notis, "skicka", boom)

    _runner(fil, CFG)._meddela_spolningar(_summary(None), fil)  # far inte kasta
