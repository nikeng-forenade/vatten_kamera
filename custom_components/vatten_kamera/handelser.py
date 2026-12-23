"""Handelser i Home Assistant: nar en spolning ar klar.

Tjansten skriver den senaste klara spolningen i `senaste_klar` (tid, fore,
efter, en fardig text). Nar den byts mellan tva hamtningar skickar
integrationen handelsen `vatten_kamera_spolning_klar`, och en automation i HA
kan skicka notisen vidare - till Telegram, mobilappen eller vad som redan
finns dar.

Modulen har inga beroenden till Home Assistant, sa att logiken gar att prova
utan HA.
"""

from __future__ import annotations

from typing import Any

EVENT_SPOLNING_KLAR = "vatten_kamera_spolning_klar"


class SpolningsVakt:
    """Haller reda pa vilken klar spolning som redan ar meddelad.

    Den forsta hamtningen efter en omstart av HA skickar ingen handelse: da
    vet vi inte om spolningen redan meddelats fore omstarten, och en notis om
    en gammal spolning ar varre an ingen.
    """

    def __init__(self) -> None:
        self._forsta = True
        self._senast: str | None = None

    def ny(self, payload: dict[str, Any], *, bild_url: str | None = None) -> dict[str, Any] | None:
        """Handelsens data om en ny spolning blivit klar sedan forra gangen, annars None."""
        klar = payload.get("senaste_klar")
        nyckel = klar.get("klar") if isinstance(klar, dict) else None
        forsta, self._forsta = self._forsta, False
        if not nyckel or nyckel == self._senast:
            if nyckel:
                self._senast = nyckel
            return None
        self._senast = nyckel
        if forsta:
            return None
        return {
            "klar": klar.get("klar"),
            "borjade": klar.get("tid"),
            "kalla": klar.get("kalla", ""),
            "fore": klar.get("fore"),
            "efter": klar.get("efter"),
            "minuter": klar.get("minuter"),
            "enhet": payload.get("unit") or "",
            "text": klar.get("text") or "Spolningen är klar",
            "spolningar_totalt": payload.get("spolningar_totalt") or 0,
            "spolningar_idag": payload.get("spolningar_idag") or 0,
            "bild_url": bild_url,
        }
