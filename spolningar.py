"""Spolningarna: nar pumpen spolar och hur manga ganger den gjort det.

Vardet pa displayen ar **liter kvar innan spolning**. Det raknar ner nar vatten
tas ut och hoppar upp igen nar pumpen har spolat - da borjar nedrakningen om fran
sin fulla kapacitet. Ett hopp uppat ar alltsa kvittot pa en spolning som redan
hant, och det gar att se i efterhand aven om tjansten inte tittade just da.

Under sjalva spolningen visar displayen en annan sida: ett streck i den andra
sifferpositionen (mat 2026-11-07: `1 2 . - 0 6`, dar den forsta siffran sitter
utanfor det kalibrerade utsnittet). Den sidan gar inte att lasa som ett varde,
och det ar meningen - vardet finns inte under spolningen. Att korningen ser
strecket ar darfor beviset pa att en spolning pagar just nu.

Bada fynden bokfors i `spolningar.jsonl`, en rad per spolning, och ses som
samma spolning om de ligger nara varandra i tid (se `FLUSH_DEDUP_HOURS`).
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from config import FLUSHES_FILE
from display_reader import Reading

log = logging.getLogger("spolningar")

# Hur manga spolningar filen sparar. En spolning tar minst ett dygn att spola
# ihop, sa 1000 rader ar flera ar av historik - och filen blir anda bara nagra
# tiotal kB.
MAX_ROWS = 1000

# Ett riktigt streck pa displayen har mittsegmentet tant. Kanten mot nasta
# siffra kan ocksa lysa svagt (cellfonstret ar inte exakt en siffra brett),
# men en siffra som tonar ut lyser i flera segment - darfor far hogst ett
# segment vid sidan av mittsegmentet vara tant.
DASH_MIN_CONFIDENCE = 0.5
DASH_OTHER_MAX_DEL = 1


def _mal(path: Path | None) -> Path:
    """Vilken fil som avses.

    Las vid anropet och inte nar modulen laddas, sa att ett test (eller en annan
    DATA_DIR) kan byta fil utan att resten av programmet behover startas om.
    """
    return path if path is not None else FLUSHES_FILE


def ar_spolning(reading: Reading) -> bool:
    """Visar den har lasningen displayens spolningssida?

    Under spolningen star ett streck i den andra sifferpositionen - det finns
    inte i nagon av de vanliga sidorna (klockan, 02:00, vardet och flodet har
    alla en siffra dar). Strecket mats som ett streck och inte som en tonande
    siffra: mittsegmentet lyser, och hogst kanten mot grannsiffran utover det.
    """
    if len(reading.digits) < 2:
        return False
    streck = reading.digits[1]
    if streck.char != "-":
        return False
    segment = dict(streck.segment_values or {})
    if not segment:
        # Ingen segmentmatning: confidensen far avgora sjalv.
        return streck.confidence >= DASH_MIN_CONFIDENCE
    if segment.get("g", 0.0) < 0.5:
        return False
    tande = sum(1 for namn, varde in segment.items() if namn != "g" and varde >= 0.5)
    return tande <= DASH_OTHER_MAX_DEL


# ---------------------------------------------------------------------------
# Filen med spolningarna
# ---------------------------------------------------------------------------


def read(*, limit: int = MAX_ROWS, path: Path | None = None) -> list[dict[str, Any]]:
    """Spolningarna i tidsordning - aldst forst.

    En trasig rad hoppas over i stallet for att hela listan ska forloras.
    """
    fil = _mal(path)
    try:
        text = fil.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except OSError as exc:
        log.warning("kunde inte lasa %s: %s", fil, exc)
        return []

    rader: list[dict[str, Any]] = []
    for rad in text.splitlines():
        if not rad.strip():
            continue
        try:
            post = json.loads(rad)
        except ValueError:
            continue
        if isinstance(post, dict) and post.get("tid"):
            rader.append(post)
    rader.sort(key=lambda post: str(post.get("tid") or ""))
    return rader[-limit:]


def write(rader: list[dict[str, Any]], *, path: Path | None = None) -> None:
    """Skriver hela filen, via en temp-fil (en lasning mitt i ser aldrig halva)."""
    fil = _mal(path)
    try:
        fil.parent.mkdir(parents=True, exist_ok=True)
        tmp = fil.with_name(fil.name + ".tmp")
        tmp.write_text(
            "".join(json.dumps(rad, ensure_ascii=False) + "\n" for rad in rader),
            encoding="utf-8",
        )
        os.replace(tmp, fil)
    except OSError as exc:
        log.warning("kunde inte skriva %s: %s", fil, exc)


def _tid(post: dict[str, Any]) -> datetime | None:
    try:
        return datetime.fromisoformat(str(post.get("tid") or ""))
    except ValueError:
        return None


def _nyligen(rader: list[dict[str, Any]], nu: datetime, timmar: float) -> bool:
    """Bokfordes en spolning nyss? Da ar det samma spolning igen."""
    if not rader:
        return False
    senaste = _tid(rader[-1])
    if senaste is None:
        return False
    return (nu - senaste) < timedelta(hours=timmar)


def _varde_sedan(rader: list[dict[str, Any]], historik: list[dict[str, Any]]) -> bool:
    """Har ett varde last efter den senaste bokforda spolningen?

    Efter en spolning kommer vardet tillbaka (hoppet upp), och forst efter det
    kan nasta spolning borja. Star displayen kvar pa spolningssidan utan att
    vardet nagonsin kommer emellan ar det samma spolning - inte en ny var sjatte
    timme.
    """
    if not rader:
        return True
    senast = str(rader[-1].get("tid") or "")
    return any(
        str(rad.get("read_at") or "") > senast and isinstance(rad.get("numeric"), (int, float))
        for rad in historik
    )


def _foregaende_varde(tid: str, historik: list[dict[str, Any]]) -> float | None:
    """Vardet i lasningen fore den har - det som hoppet mats mot."""
    fore: float | None = None
    for rad in historik:
        if str(rad.get("read_at") or "") >= tid:
            break
        varde = rad.get("numeric")
        if isinstance(varde, (int, float)):
            fore = float(varde)
    return fore


def _historik() -> list[dict[str, Any]]:
    """Lasningarna sa langt de finns - importeras har sa att modulen gar att
    anvanda for sig (och i tester) utan att lasa nagon fil."""
    import history

    return history.read()


def sammanfatta(
    *,
    rader: list[dict[str, Any]] | None = None,
    path: Path | None = None,
    nu: datetime | None = None,
) -> dict[str, Any]:
    """Hur manga spolningar som bokforts, och nar den senaste var."""
    if rader is None:
        rader = read(path=path)
    nu = nu or datetime.now()
    idag = nu.date().isoformat()
    senaste = rader[-1] if rader else None
    return {
        "spolningar_totalt": len(rader),
        "spolningar_idag": sum(1 for rad in rader if str(rad.get("tid") or "")[:10] == idag),
        "senaste_spolning": (senaste or {}).get("tid"),
        "senaste_spolning_kalla": (senaste or {}).get("kalla", ""),
    }


def registrera(
    lasning: dict[str, Any],
    *,
    spolning: bool = False,
    min_rise: float = 0.20,
    dedup_hours: float = 6.0,
    path: Path | None = None,
    historik: list[dict[str, Any]] | None = None,
    nu: datetime | None = None,
) -> dict[str, Any]:
    """Bokfor en spolning om den har lasningen ar ett bevis pa en.

    Tva bevis raknas:

    * `spolning` - korningen sag displayens spolningssida, alltsa pagar den nu.
    * vardehoppet - vardet har hoppat upp sedan forra lasningen, alltsa har
      pumpen spolat sedan dess.

    Bada kan gälla samma spolning. Ligger den forra bokforingen narmare an
    `dedup_hours` i tid raknas det som samma, och da bokfors inget nytt. Det
    gor ocksa en spolning som star kvar pa displayen utan att vardet kommer
    tillbaka emellan - forst nar ett varde last igen kan en ny spolning borja.

    Returnerar sammanfattningen plus `spolning` (pagick den under lasningen)
    och `ny` (bokfordes en spolning nu).
    """
    mal = _mal(path)
    rader = read(path=mal)
    nu = nu or datetime.now()
    tid = str(lasning.get("read_at") or nu.isoformat(timespec="seconds"))
    if historik is None:
        historik = _historik()
    # Samma spolning far inte bokforas tva ganger: dels om den forra
    # bokforingen ar farsk, dels om vardet inte har gatt att lasa sedan dess
    # (da kan ingen ny spolning ha borjat).
    dubblett = _nyligen(rader, nu, dedup_hours) or not _varde_sedan(rader, historik)
    ny: dict[str, Any] | None = None

    if spolning:
        if not dubblett:
            ny = {
                "tid": tid,
                "kalla": "sida",
                "text": "displayen visade spolningens sida",
            }
    else:
        varde = lasning.get("numeric")
        if isinstance(varde, (int, float)) and not dubblett:
            fore = _foregaende_varde(tid, historik)
            if fore is not None and float(varde) - fore >= min_rise:
                ny = {
                    "tid": tid,
                    "kalla": "hopp",
                    "fore": round(fore, 3),
                    "efter": round(float(varde), 3),
                    "hopp": round(float(varde) - fore, 3),
                    "text": "vardet hoppade upp - pumpen har spolat",
                }

    if ny is not None:
        rader.append(ny)
        write(rader[-MAX_ROWS:], path=mal)
        log.info(
            "spolning bokford (%s): %s",
            ny["kalla"],
            ny.get("text", ""),
        )

    info = sammanfatta(rader=rader, nu=nu)
    info["spolning"] = bool(spolning)
    info["ny"] = ny is not None
    return info


def spolningstext(info: dict[str, Any]) -> str:
    """En rad till granssnittet om spolningen som pagar."""
    sedan = str(info.get("senaste_spolning") or "").replace("T", " ")
    if info.get("spolning"):
        return "displayen visar spolningens sida - vardet kommer nar spolningen ar klar"
    if sedan:
        return f"senaste spolningen bokfordes {sedan}"
    return "ingen spolning bokford an"
