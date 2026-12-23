"""Notiser till Telegram: nar en spolning ar klar.

Tjansten pratar direkt med Telegrams Bot API - Home Assistant behovs inte, och
notisen kommer aven om HA ligger nere. Det enda som behovs ar en bot (fas av
@BotFather) och chatten den ska skriva till.

Token ar en hemlighet: den star bara i .env och skrivs aldrig ut. Den ingar i
adressen till API:t, och ett natverksfel fran `requests` skriver ut adressen -
darfor tvattas varje feltext innan den loggas eller visas.
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

from config import TelegramConfig

log = logging.getLogger("telegram")

API = "https://api.telegram.org"

# Telegram tar hogst 1024 tecken i en bildtext och 4096 i ett meddelande.
MAX_CAPTION = 1024
MAX_TEXT = 4096


def _dolj(text: str, token: str) -> str:
    """Tar bort token ur en feltext (den sitter i adressen)."""
    return text.replace(token, "***") if token else text


def _url(cfg: TelegramConfig, metod: str) -> str:
    return f"{API}/bot{cfg.token}/{metod}"


def _tolka_svar(response: requests.Response, cfg: TelegramConfig) -> tuple[bool, str]:
    try:
        svar = response.json()
    except ValueError:
        svar = {}
    if response.status_code < 400 and svar.get("ok"):
        return True, "skickad"
    beskrivning = _dolj(str(svar.get("description") or f"HTTP {response.status_code}"), cfg.token)
    if response.status_code == 401:
        return False, f"Telegram nekade boten ({beskrivning}) - kontrollera token"
    if "chat not found" in beskrivning.lower():
        return False, (
            f"Telegram hittar inte chatten ({beskrivning}) - kontrollera chatt-id och "
            "att du skrivit /start till boten"
        )
    return False, f"Telegram svarade: {beskrivning}"


def skicka(
    cfg: TelegramConfig,
    text: str,
    *,
    bild: str | Path | None = None,
) -> tuple[bool, str]:
    """Skickar en notis. Returnerar (lyckades, text att visa/logga).

    Med en bild skickas den med texten som bildtext. Gar bilden inte att skicka
    provas texten ensam - notisen ar viktigare an bilden.
    """
    if not cfg.token or not cfg.chat_id:
        return False, "TELEGRAM_BOT_TOKEN eller TELEGRAM_CHAT_ID saknas"

    fil = Path(bild) if bild else None
    if fil is not None and cfg.photo and fil.is_file():
        try:
            with fil.open("rb") as fh:
                response = requests.post(
                    _url(cfg, "sendPhoto"),
                    data={"chat_id": cfg.chat_id, "caption": text[:MAX_CAPTION]},
                    files={"photo": (fil.name, fh, "image/jpeg")},
                    timeout=cfg.timeout_s,
                )
            ok, svar = _tolka_svar(response, cfg)
            if ok or response.status_code == 401 or "chatten" in svar:
                return ok, svar
            log.warning("bilden gick inte att skicka (%s) - skickar texten ensam", svar)
        except (requests.RequestException, OSError) as exc:
            log.warning(
                "bilden gick inte att skicka (%s) - skickar texten ensam",
                _dolj(str(exc), cfg.token),
            )

    try:
        response = requests.post(
            _url(cfg, "sendMessage"),
            data={"chat_id": cfg.chat_id, "text": text[:MAX_TEXT]},
            timeout=cfg.timeout_s,
        )
    except requests.RequestException as exc:
        return False, f"Telegram naddes inte: {_dolj(str(exc), cfg.token)}"
    return _tolka_svar(response, cfg)


def hitta_chattar(cfg: TelegramConfig) -> list[dict[str, str]]:
    """Chattarna som nyligen skrivit till boten - for att hitta chatt-id:t.

    Telegram sparar meddelanden till boten i ett dygn. Har man skrivit /start
    till den syns chatten har, med id och namn.
    """
    if not cfg.token:
        return []
    try:
        response = requests.get(_url(cfg, "getUpdates"), timeout=cfg.timeout_s)
        svar = response.json()
    except (requests.RequestException, ValueError):
        return []
    chattar: dict[str, dict[str, str]] = {}
    for uppdatering in svar.get("result") or []:
        for nyckel in ("message", "channel_post", "my_chat_member", "edited_message"):
            chatt = (uppdatering.get(nyckel) or {}).get("chat") or {}
            if "id" not in chatt:
                continue
            namn = chatt.get("title") or " ".join(
                str(del_) for del_ in (chatt.get("first_name"), chatt.get("last_name")) if del_
            )
            chattar[str(chatt["id"])] = {"id": str(chatt["id"]), "namn": namn or chatt.get("username", "")}
    return list(chattar.values())


# ---------------------------------------------------------------------------
# Texten
# ---------------------------------------------------------------------------


def _tal(varde: Any, decimaler: int) -> str:
    """Svenskt decimaltecken: 1,85."""
    return f"{float(varde):.{decimaler}f}".replace(".", ",")


def _tid(text: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(text or ""))
    except ValueError:
        return None


def spolning_klar_text(
    rad: dict[str, Any],
    info: dict[str, Any],
    *,
    unit: str = "",
    decimaler: int = 2,
    nu: datetime | None = None,
) -> str:
    """Notisen for en spolning som ar klar.

    ✅ Spolningen är klar — 02:07
    Kvar innan nästa: 1,85 l (var 0,12)
    Pågick ca 6 min
    Spolning nr 143 · 1 i dag
    """
    nu = nu or datetime.now()
    klar = _tid(rad.get("klar")) or _tid(rad.get("tid"))
    if klar is None:
        nar = ""
    elif klar.date() == nu.date():
        nar = f" — {klar:%H:%M}"
    else:
        nar = f" — {klar:%Y-%m-%d %H:%M}"
    rader = [f"✅ Spolningen är klar{nar}"]

    enhet = f" {unit}" if unit else ""
    efter = rad.get("efter")
    if isinstance(efter, (int, float)):
        kvar = f"Kvar innan nästa: {_tal(efter, decimaler)}{enhet}"
        fore = rad.get("fore")
        if isinstance(fore, (int, float)):
            kvar += f" (var {_tal(fore, decimaler)})"
        rader.append(kvar)

    minuter = rad.get("minuter")
    if rad.get("kalla") == "hopp":
        rader.append("Upptäckt i efterhand: värdet hade hoppat upp")
    elif isinstance(minuter, (int, float)) and minuter > 0:
        rader.append(f"Pågick ca {round(minuter)} min")

    totalt = info.get("spolningar_totalt")
    if totalt:
        rader.append(f"Spolning nr {totalt} · {info.get('spolningar_idag', 0)} i dag")
    return "\n".join(rader)


def testa(cfg: TelegramConfig) -> dict[str, Any]:
    """Skickar en testnotis - for knappen i granssnittet."""
    if not cfg.token:
        return {"ok": False, "text": "TELEGRAM_BOT_TOKEN saknas - skapa en bot hos @BotFather"}
    if not cfg.chat_id:
        chattar = hitta_chattar(cfg)
        if not chattar:
            return {
                "ok": False,
                "text": (
                    "TELEGRAM_CHAT_ID saknas. Skriv /start till boten i Telegram och "
                    "tryck Testa igen, sa visas chattens id har"
                ),
            }
        hittade = ", ".join(f"{c['id']} ({c['namn']})" if c["namn"] else c["id"] for c in chattar)
        return {
            "ok": False,
            "text": f"TELEGRAM_CHAT_ID saknas. Boten har pratat med: {hittade} - fyll i ett av dem",
            "chattar": chattar,
        }

    ok, svar = skicka(cfg, "🔔 Testnotis från vattenkameran — Telegram fungerar.")
    if not ok:
        return {"ok": False, "text": svar}
    text = "testnotisen skickades"
    if not cfg.enabled:
        text += " - men notiserna ar avstangda (Skicka notiser till Telegram)"
    return {"ok": True, "text": text}
