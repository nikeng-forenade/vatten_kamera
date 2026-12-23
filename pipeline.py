"""Den nattliga korningen: lampa pa, las displayen, publicera, lampa av.

Vardet visas bara i 10-12 sekunder strax efter 02:00, sa vi kan inte noja oss
med en enstaka bild. Vi startar darfor i god tid innan, tar en bild i sekunden
genom hela fonstret och later en majoritetsrostning avgora vardet. Det ger
ocksa ett skyddsnat: en enstaka suddig bild kan inte forstora nattens lasning.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

import history
import spolningar
from camera import CameraError, HikvisionCamera
from config import (
    CAPTURES_DIR,
    INTERVAL_PAUSE_S,
    LATEST_FILE,
    ROOT,
    VERSION,
    Config,
    load_config,
)
from display_reader import (
    Calibration,
    Consensus,
    Reading,
    ReaderError,
    consensus,
    crop_roi,
    group_similar,
    image_from_crop,
    measure_cells,
    read_image,
    typical_crops,
)
from ha_client import HaError, HomeAssistant
from mqtt_publisher import MqttPublisher
from rest_publisher import RestPublisher
from status_server import set_state

log = logging.getLogger(__name__)

RUNS_DIR = CAPTURES_DIR / "runs"

# --- Autokalibrering ---------------------------------------------------------
#
# Kameran kan rubbas nagra pixlar - t.ex. nar saltbehallaren fylls - och da
# pekar cellrutorna utanfor siffrorna. En sadan korning far inget varde: 02:00
# lases som 02:90 och vardesidans siffror tappar konfidens. I stallet for att
# vanta pa en manuell omkalibrering mats rutnatet om ur korningens egna bilder.

# Hur manga av korningens sidor som mats om. Fler behovs inte - varje sida ger
# en matning per sifferposition - och varje bild kostar en stund att tolka.
AUTO_CALIBRATION_MAX_IMAGES = 24

# Mindre forskjutning an sa ar bara matbrus. Da lases det gamla rutnatet kvar,
# sa att en lyckad korning inte byter kalibrering i tid och otid.
AUTO_CALIBRATION_MIN_DRIFT_PX = 2.0


@dataclass
class RunSummary:
    version: str
    started: str
    finished: str
    frames_taken: int
    frames_readable: int
    value: str | None
    numeric: float | None
    votes: int
    confidence: float
    lamp_used: bool
    frames_dir: str | None = None
    # Bilden som visar det varde vi kom fram till - det granssnittet visar.
    image: str | None = None
    error: str = ""
    # Vad röstningen gjorde, steg för steg — så att en körning går att granska i
    # efterhand utan att kameran behöver köras om.
    page_note: str = ""
    details: list[dict] = field(default_factory=list)
    # Vart vardet gick: "mqtt", "rest", "mqtt+rest" eller tomt.
    published_to: str = ""
    # Flodet just nu - sidan efter vardet i varvet (klockan -> 02:00 -> vardet ->
    # flodet). Det sager om vatten rinner, och ar underlaget for lackagelarmet.
    flow: str | None = None
    flow_numeric: float | None = None
    flow_confidence: float = 0.0
    flow_votes: int = 0
    # Varför flodet saknas, när det inte gick att läsa.
    flow_note: str = ""
    # Satt nar rutnatet mottes om automatiskt under korningen (se AUTO_CALIBRATE).
    calibration_note: str = ""
    # Pagick en spolning under korningen? Da visar displayen sin spolningssida
    # i stallet for vardet, och korningen far inget varde - det ar meningen.
    spolning: bool = False
    spolning_text: str = ""
    # Bilden av displayens spolningssida, sa att spolningen gar att se.
    spolning_bild: str | None = None
    # Sammanstallningen ur spolningar.jsonl: hur manga som bokforts, och nar
    # den senaste var. Fylls i av `spolningar.registrera`.
    spolningar: dict = field(default_factory=dict)

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, ensure_ascii=False)

    def to_status(self, *, unit: str = "", decimals: int = 0, flow_unit: str = "") -> dict:
        """Senaste lasningen som JSON.

        Det ar vad vardestjansten svarar pa /api/latest, och vad Home
        Assistant-lasen laser. Halls liten och sjalvstaendig, sa att den som
        bara vill visa vardet slipper kanna till resten av korningen.

        `ok` betyder "finns ett varde att visa", och `lasning_ok` att just den
        HAR korningen gav ett varde. De skiljer sig nar en korning missar men
        ett aldre varde star kvar (se `write_status`).
        """
        varde = self.value is not None
        return {
            "version": self.version,
            "ok": varde,
            "value": self.value,
            "numeric": self.numeric,
            "display": f"{self.numeric:.{decimals}f}" if self.numeric is not None else None,
            # Antal decimaler, sa att mottagaren kan visa vardet utan att gissa.
            "decimals": decimals,
            "unit": unit,
            "confidence": round(self.confidence, 3),
            "votes": self.votes,
            "frames": self.frames_taken,
            "read_at": self.finished,
            # Samma tid med tidszon, sa att Home Assistant kan visa "last senast"
            # ratt aven om containern och HA star i olika tidszoner.
            "read_at_iso": _local_iso(self.finished),
            "bild": self.image,
            "bilder_i": self.frames_dir,
            "published_to": self.published_to,
            "error": self.error,
            # Satt nar rutnatet mottes om automatiskt under korningen.
            "kalibrering": self.calibration_note,
            # Gav den har korningen ett varde? Skiljer sig fran `ok` forst nar
            # korningen missade men ett aldre varde star kvar.
            "lasning_ok": varde,
            # Den senaste korningen - aven nar den missade. Det ar har den som
            # undrar varfor vardet ar gammalt hittar forklaringen.
            "senaste_forsok": {
                "ok": varde,
                "read_at": self.finished,
                "read_at_iso": _local_iso(self.finished),
                "error": self.error,
                "frames": self.frames_taken,
                "bilder_i": self.frames_dir,
            },
            # Flodet just nu, och enheten for det (kan skilja sig fran nivan).
            "flow": self.flow,
            "flow_numeric": self.flow_numeric,
            "flow_confidence": round(self.flow_confidence, 3),
            "flow_votes": self.flow_votes,
            "flow_unit": flow_unit,
            "flow_note": self.flow_note,
            # Pagar en spolning? Da visar displayen sin spolningssida (ett
            # streck i mitten) i stallet for vardet, och `error` sager det.
            "spolning": self.spolning,
            "spolning_text": self.spolning_text,
            "spolning_bild": self.spolning_bild,
            # Hur manga spolningar som bokforts, och nar den senaste var.
            "spolningar_totalt": self.spolningar.get("spolningar_totalt", 0),
            "spolningar_idag": self.spolningar.get("spolningar_idag", 0),
            "senaste_spolning": self.spolningar.get("senaste_spolning"),
            # Den senaste spolningen som blivit klar (tid, fore, efter, text).
            # Integrationen i Home Assistant skickar en handelse nar den byts.
            "senaste_klar": self.spolningar.get("senaste_klar"),
        }


def _som_tid(text: str | None) -> datetime | None:
    """Gor en sparad tidsstampel ('2026-09-21T20:21:01') till en datetime."""
    if not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _local_iso(text: str) -> str | None:
    """Gor en lokal tidsstampel ('2026-09-21T18:19:10') till en med tidszon."""
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.astimezone()
    return moment.isoformat(timespec="seconds")


# Falten som hor till sjalva VARDET. De star kvar nar en korning missar, sa
# att granssnittet och Home Assistant fortsatter visa det senaste vardet.
VARDE_FALT = (
    "value",
    "numeric",
    "display",
    "decimals",
    "unit",
    "confidence",
    "votes",
    "frames",
    "read_at",
    "read_at_iso",
    "bild",
    "bilder_i",
    "published_to",
    "flow",
    "flow_numeric",
    "flow_confidence",
    "flow_votes",
    "flow_unit",
    "flow_note",
)


def _las_status(path: Path) -> dict:
    """latest.json som den ar - eller tomt om den inte gar att lasa."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_status(
    summary: RunSummary,
    *,
    unit: str = "",
    decimals: int = 0,
    flow_unit: str = "",
    path: Path = LATEST_FILE,
) -> None:
    """Skriver senaste lasningen till latest.json.

    Skrivs till en temp-fil och byts ut, sa att en lasning som kommer mitt i
    aldrig ser en halvfardig fil.

    En korning som **inte** fick nagot varde slacker inte vardet som redan star
    dar. Missar en enda korning (dålig bild, siffran satt snett, en toning just
    i det oogonblicket) skulle vardet annars bli tomt i granssnittet och i Home
    Assistant - det ser ut som att allt ar dott trots att tjansten mater bra.
    I stallet star det senaste vardet kvar och den missade korningen beskrivs i
    `senaste_forsok`, medan `lasning_ok` sager att just den korningen missade.
    Bara ett nytt varde byter ut det gamla.
    """
    ny = summary.to_status(unit=unit, decimals=decimals, flow_unit=flow_unit)
    if summary.value is None:
        gammal = _las_status(path)
        if gammal.get("value") is not None:
            for falt in VARDE_FALT:
                if falt in gammal:
                    ny[falt] = gammal[falt]
            # Vardet som visas ar giltigt aven om forsoket missade, sa `error`
            # hor till senaste_forsok och inte till vardet.
            ny["ok"] = True
            ny["error"] = ""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(
            json.dumps(ny, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(tmp, path)
    except OSError as exc:
        log.warning("kunde inte skriva %s: %s", path, exc)


def _ladda_kalibrering(fil: Path) -> Calibration | None:
    """Kalibreringen, eller None om den inte finns an.

    Tjansten ska starta anda: granssnittet ligger i samma process, och det ar
    dar man ser vad som fattas. Forr kastades felet rakt igenom, och da dog hela
    tjansten - aven granssnittet - i en startloop dar felet bara syntes i
    journalen.
    """
    try:
        return Calibration.load(fil)
    except ReaderError:
        return None


def _rutnat_drift(
    gammalt: list[tuple[int, int, int, int]], nytt: list[tuple[int, int, int, int]]
) -> float:
    """Hur mycket sifferrutorna har flyttat sig, i bildpixlar."""
    if not gammalt or len(gammalt) != len(nytt):
        return float("inf")
    return max(
        max(abs(gammal - ny) for gammal, ny in zip(gammal_ruta, ny_ruta))
        for gammal_ruta, ny_ruta in zip(gammalt, nytt)
    )


class NightlyRunner:
    def __init__(self, cfg: Config, *, use_lamp: bool = True) -> None:
        self.cfg = cfg
        self.use_lamp = use_lamp
        self.camera = HikvisionCamera(cfg.camera)
        self.ha = HomeAssistant(cfg.ha)
        self.mqtt = MqttPublisher(cfg.mqtt)
        self.rest = RestPublisher(cfg.ha, unit=cfg.mqtt.unit)
        self.calibration = _ladda_kalibrering(cfg.calibration_file)
        if self.calibration is None:
            log.error(
                "kalibreringen saknas (%s) - tjansten kor vidare utan att lasa. Lagg in "
                "den (calibration.json i data/) eller kor 'main.py calibrate --frames 16 "
                "--save' dar tjansten kor, sa borjar den lasa av sig sjalv.",
                cfg.calibration_file,
            )
        # Hur olika tva bilder far vara for att anses visa samma varde.
        self.similarity_threshold = cfg.run.group_threshold
        self.use_camera_profile = cfg.run.use_camera_profile
        # Tidpunkten for senaste stadningen av gamla bilder.
        self._senast_stadat = 0.0

    # --- Kameralage -------------------------------------------------------

    def reload(self) -> bool:
        """Laser om .env och kalibreringen. True om nagot andrades.

        Installningarna skrivs av granssnittet till samma .env som
        kommandoraden anvander. I stallet for att krava en omstart av tjansten
        laser vi om filen mellan korningarna - da slar andrade tider, trosklar,
        adresser och losenord igenom vid nasta lasning.
        """
        try:
            ny = load_config()
        except Exception as exc:  # noqa: BLE001 - en trasig .env far inte stoppa tjansten
            log.error("kunde inte lasa om .env (%s) - kor vidare med de gamla installningarna", exc)
            return False

        andrat = ny != self.cfg
        self.cfg = ny
        self.camera = HikvisionCamera(ny.camera)
        self.ha = HomeAssistant(ny.ha)
        self.mqtt = MqttPublisher(ny.mqtt)
        self.rest = RestPublisher(ny.ha, unit=ny.mqtt.unit)
        forra = self.calibration
        self.calibration = _ladda_kalibrering(ny.calibration_file)
        if forra is None and self.calibration is not None:
            log.info("kalibreringen hittades (%s) - lasningen kan borja", ny.calibration_file)
        elif forra is not None and self.calibration is None:
            log.error("kalibreringen gick inte att lasa langre (%s)", ny.calibration_file)
        self.similarity_threshold = ny.run.group_threshold
        self.use_camera_profile = ny.run.use_camera_profile
        if andrat:
            log.info("installningarna har andrats - de galler fran nasta lasning")
        return andrat

    def _stada_bilder(self, *, var_timme: float = 1.0) -> None:
        """Tar bort bilder som ar aldre an KEEP_DAYS.

        Gors hogst en gang i timmen: korningen startar anda med nagra minuters
        mellanrum, och att lista katalogerna varje gang ar onodigt.
        """
        nu = time.time()
        if nu - self._senast_stadat < var_timme * 3600.0:
            return
        self._senast_stadat = nu
        try:
            import cleanup

            cleanup.stada(self.cfg.run.keep_days)
        except OSError as exc:  # noqa: BLE001 - en stadning far aldrig stoppa lasningen
            log.warning("kunde inte stada gamla bilder: %s", exc)

    def _apply_camera_profile(self) -> str:
        """Lanar kameran till lasprofilen och returnerar laget som ska tillbaka.

        Kameran anvands normalt till att se rummet, och i det laget branner den
        sjalvlysande displayen ut till en vit klump. Vi byter darfor bara lage
        under sjalva lasningen och lagger tillbaka det direkt efterat.
        """
        from camera_settings import CameraSettings, CameraSettingsError

        try:
            settings = CameraSettings(self.cfg.camera)
            profile = settings.load_profile()
            if not profile:
                log.info("ingen lasprofil sparad - kameralaget lamnas som det ar")
                return ""

            original = settings.capture()
            settings.apply(profile)
            log.info(
                "kameran lanas till lasprofilen: %s",
                ", ".join(f"{key}={value}" for key, value in profile.items()),
            )
            return original
        except CameraSettingsError as exc:
            log.error("kunde inte byta kameralage: %s", exc)
            return ""

    def _restore_camera(self, original_xml: str) -> None:
        """Lagger tillbaka kamerans eget lage."""
        if not original_xml:
            return

        from camera_settings import CameraSettings, CameraSettingsError

        try:
            CameraSettings(self.cfg.camera).push(original_xml)
            log.info("kameran aterstalld till sitt eget lage")
        except CameraSettingsError as exc:
            log.error("KUNDE INTE ATERSTALLA KAMERAN: %s", exc)

    # --- Publicering -------------------------------------------------------

    def _open_publishers(self) -> tuple[bool, bool]:
        """Oppnar vagarna till Home Assistant och returnerar (mqtt, rest).

        Home Assistant kan ligga pa en annan maskin an den som laser displayen,
        och da behovs egentligen ingen MQTT-broker: vardet kan ga rakt in i
        HA:s eget API med en langlivad token. Vilken vag som anvands styrs av
        PUBLISH_TO:

            auto  - MQTT om brokern svarar, annars HA:s API
            mqtt  - bara MQTT
            rest  - bara HA:s API
            bada  - till bada
            av    - inget publiceras (HACS-integrationen laser latest.json)
        """
        target = self.cfg.run.publish_to
        mqtt_up = rest_up = False

        if target in {"auto", "mqtt", "bada"}:
            mqtt_up = self.mqtt.connect()
        if target in {"rest", "bada"}:
            rest_up = self.rest.connect()
        elif target == "auto" and not mqtt_up:
            log.info("MQTT svarade inte - skickar vardet direkt till Home Assistant i stallet")
            rest_up = self.rest.connect()

        if target == "av":
            log.info("PUBLISH_TO=av - vardet publiceras inte, bara senaste.json skrivs")
        elif not (mqtt_up or rest_up):
            log.error(
                "vardet kunde inte publiceras: varken MQTT (%s) eller Home Assistant (%s) svarar",
                self.cfg.mqtt.host or "ingen broker",
                self.cfg.ha.base_url or "ingen adress",
            )
        return mqtt_up, rest_up

    # --- Tid ---------------------------------------------------------------

    def next_run_time(self, now: datetime | None = None) -> datetime:
        """Nasta gang klockslaget intraffar."""
        now = now or datetime.now()
        try:
            hour, minute, second = (int(part) for part in self.cfg.run.run_at.split(":"))
        except ValueError as exc:
            raise ValueError(f"RUN_AT maste vara HH:MM:SS, inte {self.cfg.run.run_at!r}") from exc

        target = now.replace(hour=hour, minute=minute, second=second, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        return target

    def wait_until(self, target: datetime, *, tyst: bool = False) -> None:
        """Sover till klockslaget, i kortare steg sa att avbrott fungerar.

        `tyst` anvands av den som vantar i korta steg och sjalv talar om nar
        nasta lasning ar - annars skulle loggen fyllas av mellansteg.
        """
        forsta = True
        while True:
            remaining = (target - datetime.now()).total_seconds()
            if remaining <= 0:
                return
            if remaining > 5:
                if not tyst:
                    log.info(
                        "vantar %.1f min till %s", remaining / 60.0, target.strftime("%H:%M:%S")
                    )
                time.sleep(min(remaining - 2, 60.0))
            else:
                time.sleep(min(remaining, 0.25))
            forsta = False

    # --- Lasning -----------------------------------------------------------

    def _capture_and_read(
        self,
        *,
        duration_s: float,
        frames_dir: Path | None,
        stop_when_ready: bool = True,
    ) -> tuple[
        list[Reading],
        list[tuple[Reading, Path]],
        list[tuple[Reading, bytes]],
        list[tuple[np.ndarray, int, bytes | None]],
    ]:
        """Tar bilder under `duration_s`, vager samman lika bilder och tolkar dem.

        Displayen flimrar: nagra bilder tas mitt i en uppdatering och har svagare
        siffror. Vi samlar darfor alla utsnitt forst, slar ihop de som visar
        samma sida och tolkar den typiska bilden (medianen pixel for pixel).
        Medianen vags inte ner av de svaga bilderna, sa siffrorna star kvar.

        Returnerar (lasningar, sparade filer, bilder i minnet, gruppbilder).
        Den tredje listan ar de sidor som gick att lasa - ur den skrivs
        bevisbilden nar SAVE_FRAMES ar av. Den fjarde ar en representativ bild
        per sida (bild, antal bilder bakom, JPEG) och anvands for att kunna mata
        om rutnatet utan att kameran behovs igen.
        """
        cfg = self.cfg.run
        reader_cfg = self.cfg.reader

        # Bara de sista bilderna halls i minnet - se MAX_BUFFERED_FRAMES.
        crops: deque[np.ndarray] = deque(maxlen=MAX_BUFFERED_FRAMES)
        jpegs: deque[bytes | None] = deque(maxlen=MAX_BUFFERED_FRAMES)
        deadline = time.time() + duration_s
        index = 0
        ready = ReadyTracker()
        # Andra halvan av korningen: flodessidan kommer direkt efter vardet i
        # varvet. Vi stannar forst nar bada sidorna ar fangade (eller tiden ar
        # slut), sa att flodet kommer med utan en egen korning.
        varde: str | None = None
        flode_rakning: Counter[str] = Counter()
        flode_fangat = False
        flode_frist: float | None = None
        spolningsbilder = 0
        borjade = time.time()

        while time.time() < deadline:
            if _AVBRYT.is_set():
                log.info("korningen avbruten - kameran behovs till nagot annat")
                break
            frame_started = time.time()
            index += 1

            try:
                frame = self.camera.snapshot()
            except CameraError as exc:
                log.warning("bild %d misslyckades: %s", index, exc)
                time.sleep(max(0.0, cfg.interval_s - (time.time() - frame_started)))
                continue

            try:
                crop = crop_roi(frame.image, self.calibration.roi, reader_cfg.channel)
            except ReaderError as exc:
                log.warning("kunde inte lasa ut ROI ur bild %d: %s", index, exc)
                time.sleep(max(0.0, cfg.interval_s - (time.time() - frame_started)))
                continue

            crops.append(crop)
            jpegs.append(frame.jpeg if frames_dir is not None else None)
            log.debug("bild %d tagen", index)

            # Displayen visar vardet strax efter att den visat 02:00. Sa snart vi
            # sett den sekvensen nagra bilder i rad ar vardet fangat - och da
            # tittar vi vidare efter flodessidan som kommer direkt efter.
            lasning = read_image(
                image_from_crop(crop, self.calibration.roi),
                self.calibration,
                reader_cfg,
            )

            if stop_when_ready:
                if flode_fangat:
                    break
                if flode_frist is None and spolningar.ar_spolning(lasning):
                    spolningsbilder += 1
                    if spolningsbilder >= SPOLNING_STOP_FRAMES:
                        log.info(
                            "displayen visar spolningens sida (%d bilder) - en spolning pagar,"
                            " korningen slutar titta",
                            spolningsbilder,
                        )
                        break
                if (
                    flode_frist is None
                    and not ready.saw_recharge
                    and time.time() - borjade >= UTAN_SPOLTTID_S
                ):
                    log.warning(
                        "displayen har inte visat spolttiden (02:00) pa %.0f s - korningen"
                        " slutar titta (spolar pumpen, eller har kameran flyttat sig?)",
                        UTAN_SPOLTTID_S,
                    )
                    break
                if flode_frist is None:
                    if ready.feed(lasning):
                        varde = ready.value
                        log.info(
                            "displayen visade spolttiden och vardesidan efter den (%r i %d bilder"
                            " i rad) - vardet ar fangat",
                            ready.value,
                            ready.streak,
                        )
                        if not (cfg.read_flow and cfg.flow_extra_s > 0):
                            break
                        flode_frist = time.time() + cfg.flow_extra_s
                elif (
                    lasning.ok
                    and lasning.confidence > 0.0
                    and lasning.value
                    and lasning.value != varde
                ):
                    # En last sida som inte ar vardet: det ar flodet.
                    flode_rakning[lasning.value] += 1
                    if flode_rakning.most_common(1)[0][1] >= READY_FRAMES:
                        flode_fangat = True
                        log.info("flodessidan visade %r - korningen ar klar", lasning.value)
                        break

            if flode_frist is not None and time.time() >= flode_frist:
                log.info(
                    "flodessidan syntes inte inom %.0f s efter vardet - korningen stannar anda",
                    cfg.flow_extra_s,
                )
                break

            time.sleep(max(0.0, cfg.interval_s - (time.time() - frame_started)))

        if not crops:
            return [], [], [], []

        groups = group_similar(crops, self.similarity_threshold)
        log.info("%d bilder i %d grupper (samma sida slas ihop till en typisk bild)",
                 len(crops), len(groups))

        readings: list[Reading] = []
        saved: list[tuple[Reading, Path]] = []
        # Bilder som gick att lasa, i minnet: nar SAVE_FRAMES ar av sparas bara
        # bevisbilden for det varde som till slut publiceras - en bild i stallet
        # for en per lasbar sida. Da blir ett dygn nagra tiotals MB, inte hundra.
        kandidater: list[tuple[Reading, bytes]] = []
        # En representativ bild per sida, for autokalibreringen. Den byggs ur
        # korningens egna utsnitt, sa att rutnatet kan matas om aven efter att
        # kameran lamnats tillbaka.
        gruppbilder: list[tuple[np.ndarray, int, bytes | None]] = []

        for group_number, indices in enumerate(groups, start=1):
            typical = typical_crops(crops, indices)
            bild = image_from_crop(typical, self.calibration.roi)
            reading = read_image(
                bild,
                self.calibration,
                reader_cfg,
                timestamp=float(len(indices)),
            )
            # Rosten vager lika tungt som antalet bilder i gruppen. Annars kan
            # tio bilder av samma sida bara bli en enda rost i rostningen.
            reading.weight = len(indices)
            readings.append(reading)

            if reading.ok:
                log.info(
                    "grupp %d (%d bilder): %r konfidens %.2f",
                    group_number, len(indices), reading.value, reading.confidence,
                )
            else:
                log.info("grupp %d (%d bilder): inget varde", group_number, len(indices))

            middle = indices[len(indices) // 2]
            payload = jpegs[middle]
            gruppbilder.append((bild, len(indices), payload))

            if frames_dir is not None and cfg.save_frames:
                # Hela serien sparas: aven sidor utan varde (om inte
                # SAVE_ONLY_SUCCESS), sa att avlasaren kan matas om i efterhand.
                if reading.ok or not cfg.save_only_success:
                    if payload:
                        frames_dir.mkdir(parents=True, exist_ok=True)
                        path = frames_dir / (
                            f"grupp{group_number:02d}_{len(indices)}bilder_"
                            f"{_safe_name(reading.value)}.jpg"
                        )
                        path.write_bytes(payload)
                        saved.append((reading, path))
            elif reading.ok and payload:
                kandidater.append((reading, payload))

        # Spara ett forslag per lasbar sida i minnet. Vilken som blir beviset
        # avgor rostningen i run_once - det ar ju vardet som publiceras som ska
        # kunna kontrolleras, inte den sida som rakar ha hogst konfidens.
        return readings, saved, kandidater, gruppbilder

    def _tolka(
        self, readings: list[Reading], *, avbruten: bool = False
    ) -> tuple[list[Reading], list[Reading], str, str, Consensus, Consensus]:
        """Rostar fram vardet och flodet ur korningens lasningar.

        Returnerar (vardesida, flodessida, anteckning, flodesanteckning, varde,
        flode). Sidvarvet ar klockan -> 02:00 -> VARDET -> flodet, och bada
        vardesidorna ser likadana ut for avlasaren - bara ordningen skiljer dem
        at. Darfor rostas bara sidorna som foljer pa spolttiden.
        """
        cfg = self.cfg.run
        decimals = self.cfg.reader.decimals
        far_publicera_varde, avbrottsnotis = far_publicera(readings, avbruten=avbruten)
        target, page_note = voting_targets(readings)
        if not far_publicera_varde:
            target, page_note = [], avbrottsnotis
        flode_sida, flow_note = flow_targets(readings, _page_value_av(target))
        result = consensus(
            target,
            min_agreement=cfg.min_agreement,
            min_confidence=cfg.min_confidence,
            decimals=decimals,
        )
        flode = (
            consensus(
                flode_sida,
                min_agreement=cfg.min_agreement,
                min_confidence=cfg.min_confidence,
                decimals=decimals,
            )
            if flode_sida
            else Consensus(value=None, votes=0, total=0, confidence=0.0)
        )
        return target, flode_sida, page_note, flow_note, result, flode

    def _lasa_bilder(
        self, bilder: list[tuple[np.ndarray, int, bytes | None]], calibration: Calibration
    ) -> list[Reading]:
        """Tolkar korningens sidor med en annan kalibrering."""
        readings: list[Reading] = []
        for bild, vikt, _payload in bilder:
            reading = read_image(
                bild, calibration, self.cfg.reader, timestamp=float(vikt)
            )
            reading.weight = vikt
            readings.append(reading)
        return readings

    def _autokalibrera(
        self, bilder: list[tuple[np.ndarray, int, bytes | None]]
    ) -> tuple[list[Reading], str] | None:
        """Mater om rutnatet ur korningens egna bilder.

        Det nya rutnatet sparas bara om det ger ett giltigt varde i samma
        bildserie - alltsa om det bade hittar spolttidssidan (02:00) och far
        vardesidan efter den att ga ihop. Da har kameran flyttat sig, och da ar
        en ny kalibrering ratt svar. Ger det inget varde behalls det gamla
        rutnatet, sa att en dalig bildserie inte forstor en fungerande
        kalibrering.
        """
        if not bilder or self.calibration is None:
            return None

        # De sidor som vilar pa flest bilder ar stadigast. Att mata pa alla
        # grupper skulle ta minuter nar en korning aldrig hittar vardet.
        valda = sorted(bilder, key=lambda item: item[1], reverse=True)[
            :AUTO_CALIBRATION_MAX_IMAGES
        ]
        try:
            rutor, rapport = measure_cells(
                [bild for bild, _vikt, _payload in valda],
                self.calibration.roi,
                self.cfg.reader,
                self.cfg.reader.digit_count,
                prior=self.calibration.cell_boxes,
            )
        except ReaderError as exc:
            log.warning("autokalibrering: kunde inte mata rutnatet (%s) - behaller det gamla", exc)
            return None

        drift = _rutnat_drift(self.calibration.cell_boxes, rutor)
        if drift < AUTO_CALIBRATION_MIN_DRIFT_PX:
            log.info(
                "autokalibrering: rutnatet ligger redan ratt (drift %.1f px) - behaller det",
                drift,
            )
            return None

        roi = self.calibration.roi
        if any(
            box[0] < roi[0] or box[1] < roi[1] or box[2] > roi[2] or box[3] > roi[3]
            for box in rutor
        ):
            log.warning(
                "autokalibrering: det uppmatta rutnatet ligger utanfor utsnittet %s"
                " - behaller det gamla (utoka CALIBRATION_ROI och kalibrera om for hand)",
                roi,
            )
            return None

        ny = Calibration(
            roi=roi,
            digit_count=self.cfg.reader.digit_count,
            cell_boxes=list(rutor),
            notes=(
                f"autokalibrerad {datetime.now():%Y-%m-%d %H:%M} - rutnatet hade drivit"
                f" {drift:.0f} px sedan forra kalibreringen"
            ),
        )

        readings = self._lasa_bilder(bilder, ny)

        # Under en spolning finns varken 02:00 eller nagot varde att prova det
        # nya rutnatet mot - men spolningssidan gar att kanna igen: ett streck
        # i position 2 med mittsegmentet tant och inget annat. Ser det nya
        # rutnatet den sidan (och det gamla inte gjorde det, annars hade vi
        # inte kommit hit) sitter det ratt. Matt 2026-12-23: kameran flyttade
        # sig 15 px vid saltpafyllning mitt under en spolning, och strecket
        # hamnade i segment e i stallet for g.
        spolningsbilder = sum(
            max(1, reading.weight) for reading in readings if spolningar.ar_spolning(reading)
        )
        if spolningsbilder >= SPOLNING_MIN_FRAMES:
            bevis = f"spolningssidan i {spolningsbilder} bilder"
        else:
            if not has_recharge_page(readings):
                log.warning(
                    "autokalibrering: det nya rutnatet hittade varken spolttidssidan (02:00)"
                    " eller spolningssidan - behaller det gamla"
                )
                return None

            _target, _flode_sida, _page_note, _flow_note, result, _flode = self._tolka(readings)
            if not result.ok:
                log.warning(
                    "autokalibrering: det nya rutnatet gav inget varde (basta siffra"
                    " %.2f mot kravet %.2f) - behaller det gamla",
                    max((reading.confidence for reading in readings), default=0.0),
                    self.cfg.run.min_confidence,
                )
                return None
            bevis = f"vardet {result.value!r} (konfidens {result.confidence:.2f})"

        try:
            ny.save(self.cfg.calibration_file)
        except OSError as exc:
            log.warning("autokalibrering: kunde inte spara %s: %s", self.cfg.calibration_file, exc)
            return None

        self.calibration = ny
        log.info(
            "autokalibrering: rutnatet hade drivit %.1f px - matt om och sparat, det nya ser %s",
            drift,
            bevis,
        )
        for line in rapport:
            log.debug("autokalibrering: %s", line)
        return readings, f"rutnatet flyttades {drift:.0f} px och lastes om automatiskt"

    def _skriv_bevis(
        self,
        run_dir: Path | None,
        kandidater: list[tuple[Reading, bytes]],
        value: str | None,
    ) -> Path | None:
        """Skriver bilden for det varde som publiceras.

        Anvands nar SAVE_FRAMES ar av: da sparas bara en bild per korning -
        beviset - i stallet for en per lasbar sida.
        """
        if run_dir is None or value is None:
            return None
        matchande = [(r, data) for r, data in kandidater if r.value == value]
        if not matchande:
            return None
        reading, payload = max(matchande, key=lambda par: (par[0].confidence, par[0].weight))
        try:
            run_dir.mkdir(parents=True, exist_ok=True)
            path = run_dir / f"bevis_{_safe_name(value)}.jpg"
            path.write_bytes(payload)
            return path
        except OSError as exc:
            log.warning("kunde inte spara bevisbilden: %s", exc)
            return None

    def _skriv_spolningsbild(
        self, run_dir: Path | None, kandidater: list[tuple[Reading, bytes]]
    ) -> str | None:
        """Sparar bilden av displayens spolningssida - sa att spolningen gar att se.

        Utan den star bevisbilden kvar fran det senaste vardet, och da ser det ut
        som att displayen visar vardet fast den visar spolningens sida.
        """
        if run_dir is None:
            return None
        matchande = [(r, data) for r, data in kandidater if spolningar.ar_spolning(r)]
        if not matchande:
            return None
        reading, payload = max(matchande, key=lambda par: par[0].weight)
        try:
            run_dir.mkdir(parents=True, exist_ok=True)
            path = run_dir / f"spolning_{_safe_name(reading.value)}.jpg"
            path.write_bytes(payload)
            return str(path)
        except OSError as exc:
            log.warning("kunde inte spara spolningsbilden: %s", exc)
            return None

    def _pick_evidence(self, saved: list[tuple[Reading, Path]], value: str | None) -> Path | None:
        """Valjer den bild som bast visar det varde vi kom fram till."""
        if not saved or value is None:
            return None
        matching = [(r, p) for r, p in saved if r.value == value]
        if not matching:
            return None
        best = max(matching, key=lambda item: item[0].confidence)
        return best[1]

    # --- Korning -----------------------------------------------------------

    def run_once(
        self,
        *,
        duration_s: float | None = None,
        save: bool = True,
        stop_when_ready: bool | None = None,
    ) -> RunSummary:
        """En komplett korning: lampa pa -> las -> publicera -> lampa av."""
        if self.calibration is None:
            # Utan kalibrering gar det inte att lasa - men korningen ska inte
            # kracha, och ingen falsk lasning ska hamna i historiken.
            log.warning(
                "hoppar over lasningen - kalibreringen saknas (%s). Se 'Installningar' "
                "i granssnittet eller lagg in calibration.json i data/.",
                self.cfg.calibration_file,
            )
            nu = datetime.now().isoformat(timespec="seconds")
            return RunSummary(
                version=VERSION,
                started=nu,
                finished=nu,
                frames_taken=0,
                frames_readable=0,
                value=None,
                numeric=None,
                votes=0,
                confidence=0.0,
                lamp_used=False,
                error="kalibreringen saknas",
            )

        cfg = self.cfg.run
        duration = duration_s if duration_s is not None else cfg.window_s
        stop_early = cfg.stop_when_ready if stop_when_ready is None else stop_when_ready
        started = datetime.now()

        run_dir = RUNS_DIR / started.strftime("%Y%m%d_%H%M%S") if save else None
        lamp_is_on = False
        error = ""
        page_note = ""
        published_to = ""
        spolning = False
        spolning_bild: str | None = None
        original_camera_xml = ""
        readings: list[Reading] = []
        details: list[dict] = []
        result = Consensus(value=None, votes=0, total=0, confidence=0.0)
        flode = Consensus(value=None, votes=0, total=0, confidence=0.0)
        image: str | None = None
        kalibreringsnotis = ""

        log.info("startar korning (version %s), fonster %.0f s", VERSION, duration)
        set_state(running=True, started=started.isoformat(timespec="seconds"))
        _AVBRYT.clear()
        self._stada_bilder()

        try:
            mqtt_up, rest_up = self._open_publishers()

            if self.use_camera_profile:
                original_camera_xml = self._apply_camera_profile()

            if self.use_lamp and self.ha.has_lamp:
                try:
                    lamp_is_on = self.ha.lamp_on()
                    if lamp_is_on:
                        log.info(
                            "vantar %.1f s pa att lampan och kameran staller in sig",
                            cfg.lamp_warmup_s,
                        )
                        time.sleep(cfg.lamp_warmup_s)
                except HaError as exc:
                    log.error("kunde inte tanda lampan: %s", exc)
                    error = f"lampan: {exc}"
            elif self.use_lamp:
                log.warning("ingen lampa konfigurerad - laser utan belysning")

            readings, saved, kandidater, gruppbilder = self._capture_and_read(
                duration_s=duration,
                frames_dir=run_dir,
                stop_when_ready=stop_early,
            )

            # Blev korningen avbruten (granssnittet behovde kameran)? Da har den
            # inte sett ett helt varv, och far darfor inte publicera nagot om
            # spolttidssidan inte hanns med.
            avbruten = avbrott_begart()
            target, flode_sida, page_note, flow_note, result, flode = self._tolka(
                readings, avbruten=avbruten
            )

            # Kameran kan ha rubbats nagra pixlar - t.ex. vid saltpafyllning - och
            # da pekar matfonstren utanfor siffrorna: spolttiden 02:00 lases som
            # 02:90 och vardesidans siffror tappar konfidens. Mata om rutnatet ur
            # korningens egna bilder och prova igen. Det sparas bara om det nya
            # rutnatet ger ett giltigt varde i samma bildserie.
            #
            # Under en spolning finns inget varde att kalibrera mot - da vore
            # omprovningen bara en lang vantan utan svar.
            spolningsbilder = sum(
                max(1, reading.weight) for reading in readings if spolningar.ar_spolning(reading)
            )
            if (
                result.value is None
                and cfg.auto_calibrate
                and not avbruten
                and gruppbilder
                and spolningsbilder < SPOLNING_MIN_FRAMES
            ):
                omkalibrerad = self._autokalibrera(gruppbilder)
                if omkalibrerad is not None:
                    readings, kalibreringsnotis = omkalibrerad
                    # Bevisbilden ska komma fran det varde som nu lases ur
                    # samma bilder - inte fran den gamla tolkningen.
                    kandidater = [
                        (reading, payload)
                        for reading, (_bild, _vikt, payload) in zip(readings, gruppbilder)
                        if reading.ok and payload
                    ]
                    target, flode_sida, page_note, flow_note, result, flode = self._tolka(
                        readings
                    )

            voted = {id(reading) for reading in target}
            # Under en spolning visar displayen en annan sida i stallet for
            # vardet: ett streck i den andra positionen. Den sidan gar inte att
            # lasa som ett varde, och det ar poangen - da pagar spolningen.
            # Bilderna raknas om har, sa att en omkalibrering i mellanlaget inte
            # kan gomma spolningssidan.
            spolningsbilder = sum(
                max(1, reading.weight) for reading in readings if spolningar.ar_spolning(reading)
            )
            spolning = result.value is None and spolningsbilder >= SPOLNING_MIN_FRAMES
            if spolning:
                log.info(
                    "displayen visar spolningens sida i %d bilder - en spolning pagar",
                    spolningsbilder,
                )
            # Flodet star pa sidan efter vardet. Den rostas for sig, och bara om
            # den gar att lasa - ett felaktigt flode skulle kunna se ut som ett
            # lackage och larma i onodan.
            voted |= {id(reading) for reading in flode_sida}
            details = [
                {
                    "grupp": number,
                    "bilder": max(1, reading.weight),
                    "sida": (
                        "spolning"
                        if spolningar.ar_spolning(reading)
                        else "flode"
                        if id(reading) in {id(r) for r in flode_sida}
                        else page_kind(reading)
                    ),
                    "varde": reading.value,
                    "konfidens": round(reading.confidence, 2),
                    "rostad": id(reading) in voted,
                }
                for number, reading in enumerate(readings, start=1)
            ]
            if page_note:
                log.warning("%s", page_note)
            elif len(target) == len(readings):
                log.info("ingen spolttidssida i fonstret - rostar om alla %d lasningar", len(target))
            else:
                log.info(
                    "rostar om %d av %d lasningar - de som foljer pa spolttidssidan",
                    len(target),
                    len(readings),
                )

            log.info(
                "rostning: %s (%d roster, konfidens %.2f)",
                result.value or "inget varde",
                result.votes,
                result.confidence,
            )

            if flode.value is not None:
                log.info("flodet: %s %s (konfidens %.2f)", flode.value, cfg.flow_unit, flode.confidence)
            elif cfg.read_flow:
                log.info("inget flode i den har korningen (%s)", flow_note or "sidan syntes inte")

            evidence = self._pick_evidence(saved, result.value)
            if evidence is None:
                # SAVE_FRAMES=av: da skrivs bara beviset, har.
                evidence = self._skriv_bevis(run_dir, kandidater, result.value)
            image = str(evidence) if evidence else None
            if spolning:
                spolning_bild = self._skriv_spolningsbild(run_dir, kandidater)

            if result.ok:
                if mqtt_up:
                    self.mqtt.publish_result(result, read_at=datetime.now(), image=image)
                if rest_up:
                    self.rest.publish_result(result, read_at=datetime.now(), image=image)
                published_to = "+".join(
                    name for name, up in (("mqtt", mqtt_up), ("rest", rest_up)) if up
                )
            else:
                if spolning:
                    # Displayen visar spolningens sida: vardet finns inte forran
                    # spolningen ar klar. Det ar inget fel - det ar meningen.
                    reason = (
                        "spolning pagar - displayen visar spolningens sida, "
                        "vardet lases nar spolningen ar klar"
                    )
                else:
                    reason = _failure_reason(readings, cfg.min_confidence, note=page_note)
                if mqtt_up:
                    self.mqtt.publish_failure(reason)
                if rest_up:
                    self.rest.publish_failure(reason)
                if cfg.notify_on_failure and self.ha.configured:
                    self.ha.notify(f"Kunde inte lasa pumpdisplayen: {reason}")
                error = error or reason

        except Exception as exc:  # noqa: BLE001 - en nattlig korning far aldrig krascha tyst
            log.exception("ovantat fel under korningen")
            error = str(exc)
        finally:
            if lamp_is_on:
                try:
                    self.ha.lamp_off()
                except HaError as exc:
                    log.error("kunde inte slacka lampan: %s", exc)

            self._restore_camera(original_camera_xml)

            summary = RunSummary(
                version=VERSION,
                started=started.isoformat(timespec="seconds"),
                finished=datetime.now().isoformat(timespec="seconds"),
                frames_taken=sum(max(1, r.weight) for r in readings),
                frames_readable=sum(max(1, r.weight) for r in readings if r.ok),
                value=result.value,
                numeric=result.numeric,
                votes=result.votes,
                confidence=result.confidence,
                lamp_used=lamp_is_on,
                frames_dir=str(run_dir) if run_dir else None,
                image=image,
                error=error,
                page_note=page_note,
                details=details,
                published_to=published_to,
                flow=flode.value,
                flow_numeric=flode.numeric,
                flow_confidence=flode.confidence,
                flow_votes=flode.votes,
                flow_note=flow_note,
                calibration_note=kalibreringsnotis,
                spolning=spolning,
                spolning_bild=spolning_bild,
            )

            # Spolningen bokfors har: antingen for att korningen sag displayens
            # spolningssida (den pagar nu), eller for att vardet hoppat upp
            # sedan forra lasningen (pumpen har spolat). Bada ar samma spolning
            # om de ligger nara varandra i tid.
            spolningsfil = getattr(self.cfg, "flushes_file", None)
            if spolningsfil is not None:
                summary.spolningar = spolningar.registrera(
                    {"read_at": summary.finished, "numeric": summary.numeric},
                    spolning=spolning,
                    min_rise=cfg.flush_min_rise,
                    dedup_hours=cfg.flush_dedup_hours,
                    path=spolningsfil,
                )
                summary.spolning_text = spolningar.spolningstext(summary.spolningar)
                klar = summary.spolningar.get("senaste_klar")
                if klar:
                    # Fardig text for notisen, sa att en automation i Home
                    # Assistant kan skicka den rakt av.
                    import telegram_notis

                    klar["text"] = telegram_notis.spolning_klar_text(
                        klar,
                        summary.spolningar,
                        unit=self.cfg.mqtt.unit,
                        decimaler=self.cfg.reader.decimals,
                    )
                self._meddela_spolningar(summary, spolningsfil)
            elif spolning:
                summary.spolning_text = spolningar.spolningstext({"spolning": True})

            # Senaste lasningen pa disk, for vardestjansten och Home Assistant.
            # Missade korningen vardet star det forra vardet kvar (se
            # write_status) - den har korningen syns i senaste_forsok i stallet.
            status = summary.to_status(
                unit=self.cfg.mqtt.unit,
                decimals=self.cfg.reader.decimals,
                flow_unit=self.cfg.run.flow_unit,
            )
            write_status(
                summary,
                unit=self.cfg.mqtt.unit,
                decimals=self.cfg.reader.decimals,
                flow_unit=self.cfg.run.flow_unit,
            )
            # ... och i historiken, som granssnittets graf ritas ur. Har skrivs
            # korningen som den blev - en missad korning blir en missad punkt i
            # grafen, aven om senaste vardet star kvar i latest.json.
            history.append(status)

            if run_dir is not None:
                run_dir.mkdir(parents=True, exist_ok=True)
                (run_dir / "summary.json").write_text(summary.to_json(), encoding="utf-8")

            self.mqtt.disconnect()
            self.rest.disconnect()
            self.camera.close()
            set_state(
                running=False,
                last_finished=summary.finished,
            )

        return summary

    def _meddela_spolningar(self, summary: RunSummary, spolningsfil: Path) -> None:
        """Notis till Telegram for varje spolning som ar klar men inte meddelad.

        Den som blev klar i den har lasningen far bilden av displayen med sig.
        En notis som inte gick fram provas igen vid nasta lasning (se
        `spolningar.ej_meddelade`). Far aldrig stoppa korningen.
        """
        telegram = getattr(self.cfg, "telegram", None)
        if telegram is None or not telegram.configured:
            return
        try:
            import telegram_notis

            nu_klar = (summary.spolningar.get("klar") or {}).get("tid")
            for rad in spolningar.ej_meddelade(path=spolningsfil):
                text = telegram_notis.spolning_klar_text(
                    rad,
                    summary.spolningar,
                    unit=self.cfg.mqtt.unit,
                    decimaler=self.cfg.reader.decimals,
                )
                bild = summary.image if rad.get("tid") == nu_klar else None
                ok, svar = telegram_notis.skicka(telegram, text, bild=bild)
                if ok:
                    log.info("notis om spolningen skickad till Telegram")
                else:
                    log.warning("notisen om spolningen gick inte fram: %s", svar)
                spolningar.markera_notis(
                    str(rad.get("tid")), "skickad" if ok else svar, path=spolningsfil
                )
        except Exception:  # noqa: BLE001 - en notis far aldrig fallet korningen
            log.exception("notisen om spolningen kraschade")

    def run_forever(self) -> None:
        """Vantar in nasta klockslag och kor, om och om igen.

        Startar ocksa vardestjansten, sa att Home Assistant kan lasa senaste
        vardet nar som helst - inte bara i den stund korningen paga.
        """
        from status_server import StatusServer

        status = StatusServer()
        status.start()
        set_state(loop=True)
        try:
            self._run_forever()
        finally:
            set_state(loop=False)
            status.stop()

    def next_interval_start(self, *, after: datetime | None = None) -> datetime:
        """Nasta korning i lage 'intervall'."""
        return self.nasta_efter(datetime.now() if after is None else after)

    def nasta_efter(self, senast: datetime) -> datetime:
        """Nasta lasning, raknat fran nar den forra blev klar.

        Takten ar alltid var EVERY_MINUTES minut efter den forra lasningen -
        inte efter klockan - sa att en lasning som tar lang tid inte forskjuter
        schemat. EVERY_MINUTES=0 betyder "hela tiden": da startar nasta lasning
        efter en kort paus (en lasning tar anda en dryg minut).

        Vardet las ur `self.cfg`, som uppdateras av `reload()`. Andrar man
        intervallet i granssnittet slar det darfor igenom direkt - aven mitt i
        en vila.
        """
        minuter = self.cfg.run.every_minutes
        if minuter <= 0:
            return senast + timedelta(seconds=INTERVAL_PAUSE_S)
        return senast + timedelta(seconds=max(60.0, minuter * 60.0))

    def busy(self) -> bool:
        """Ar en lasning redan i gang (t.ex. 'Las nu' i granssnittet)?

        Bada kor i samma process, och kameran kan bara anvandas av en i taget -
        den schemalagda korningen hoppar darfor over i stallet for att krocka.
        """
        from status_server import get_state

        return bool(get_state().get("running"))

    def run_once_if_free(self) -> RunSummary | None:
        """Kor om ingen annan lasning paga, annars None."""
        if self.busy():
            log.warning("en lasning paga redan - hoppar over den har gangen")
            return None
        return self.run_once()

    def _vanta_till(self, mal: Callable[[], datetime], *, lage: str) -> bool:
        """Vantar tills `mal()` visar en tid som passerat.

        Malet raknas om med jamna mellanrum, och `.env` lases om samtidigt - sa
        byter man intervall, klockslag eller laslage i granssnittet slar det
        igenom direkt, utan att tjansten startas om.

        Returnerar False om laslaget andrades (da ska slingan lamna over).
        """
        forra: datetime | None = None
        while True:
            self.reload()
            if self.cfg.run.mode != lage:
                log.info("laslaget har andrats till %s", self.cfg.run.mode)
                return False

            target = mal()
            set_state(next_run=target.isoformat(timespec="seconds"))
            if target != forra:
                kvar = (target - datetime.now()).total_seconds()
                if kvar > 0:
                    log.info(
                        "nasta lasning %s (om %.1f min)",
                        target.strftime("%H:%M:%S"),
                        kvar / 60.0,
                    )
                forra = target

            kvar = (target - datetime.now()).total_seconds()
            if kvar <= 0:
                return True
            # Sov i korta steg, sa att en andrad installning marks snart.
            self.wait_until(
                datetime.now() + timedelta(seconds=min(kvar, VANTE_STEG_S)), tyst=True
            )

    def _run_forever(self) -> None:
        """Kor enligt laget i MODE - och byter lage om .env andras.

        Läsläget kan alltsa bytas i granssnittet utan att tjansten startas om:
        varje varv laser om .env, och andras laget lamnar slingan och en ny
        borjar.
        """
        while True:
            self.reload()
            mode = self.cfg.run.mode
            set_state(mode=mode)
            if mode == "manuell":
                self._kor_manuellt()
            elif mode == "intervall":
                self._kor_intervall()
            else:
                self._kor_natt()

    def _kor_manuellt(self) -> None:
        """Ingen automatisk lasning - tjansten vantar pa att nagon trycker."""
        log.info("MODE=manuell - ingen lasning startas automatiskt, tryck 'Las nu' i granssnittet")
        set_state(next_run=None, mode="manuell")
        while True:
            time.sleep(30.0)
            if self.reload() and self.cfg.run.mode != "manuell":
                log.info("laslaget har andrats till %s", self.cfg.run.mode)
                return

    def _kor_intervall(self) -> None:
        """Laser hela tiden: direkt, och sedan var EVERY_MINUTES minut."""
        if self.cfg.run.every_minutes <= 0:
            log.info("MODE=intervall - laser hela tiden (EVERY_MINUTES=0)")
        else:
            log.info(
                "MODE=intervall - laser nu och sedan var %.0f minut", self.cfg.run.every_minutes
            )
        senast = datetime.now()
        while True:
            set_state(mode="intervall")
            summary = self.run_once_if_free()
            if summary is not None:
                log.info(
                    "klar: varde=%s roster=%d konfidens=%.2f fel=%s",
                    summary.value, summary.votes, summary.confidence, summary.error or "-",
                )
                senast = _som_tid(summary.finished) or datetime.now()
            else:
                # En annan lasning var i gang (t.ex. 'Las nu'). Raknas inte
                # takten om fran nu ligger nasta lasning kvar i det forflutna,
                # och da forsoker slingan igen direkt - tusentals ganger i
                # sekunden, med en varning i loggen varje gang, tills den
                # andra lasningen ar klar. Den ger ju ett farskt varde anda.
                senast = datetime.now()

            # Nasta lasning = den forra blev klar + EVERY_MINUTES. Malet raknas om
            # under vilan, sa att en andrad tid i granssnittet galler direkt.
            if not self._vanta_till(lambda: self.nasta_efter(senast), lage="intervall"):
                return

    def _kor_natt(self) -> None:
        """Vantar in klockslaget och laser tills vardet ar fangat."""
        while True:
            target = self.next_run_time() - timedelta(seconds=self.cfg.run.pre_start_s)
            log.info("nasta korning startar %s", target.strftime("%Y-%m-%d %H:%M:%S"))
            # Klockslaget raknas om under vilan, sa att en andrad RUN_AT galler.
            if not self._vanta_till(
                lambda: self.next_run_time() - timedelta(seconds=self.cfg.run.pre_start_s),
                lage="natt",
            ):
                return

            summary = self.run_once_if_free()
            if summary is not None:
                log.info(
                    "klar: varde=%s roster=%d konfidens=%.2f fel=%s",
                    summary.value, summary.votes, summary.confidence, summary.error or "-",
                )

            # Sov vidare till strax innan nasta klockslag.
            if not self._vanta_till(
                lambda: self.next_run_time() - timedelta(seconds=self.cfg.run.pre_start_s),
                lage="natt",
            ):
                return


def page_kind(reading: Reading) -> str:
    """Vad displayen visade i den har lasningen.

    Displayen vaxlar mellan tidssidor (klockan och spolttiden, alla fyra
    positioner tands) och vardesidor (vardet star i position 2-4, den forsta ar
    slackt). Tidssidorna far konfidens 0 av `REQUIRE_BLANK_FIRST`, sa en lasning
    med konfidens kvar ar en vardesida.
    """
    if not reading.digits:
        return "okant"
    if all(not digit.blank for digit in reading.digits):
        return "tid"
    if reading.ok and reading.confidence > 0.0:
        return "varde"
    return "okant"


# Nar granssnittet ska kalibrera om behover det kameran sjalv: kameran (en
# 2014-modell) svarar bara en i taget, och tva samtidiga pollningar ger
# 'Connection aborted' - da tar bada dubbelt sa lang tid i stallet.
_AVBRYT = threading.Event()


def begar_avbrott() -> None:
    """Ber en pagaende korning att sluta ta bilder (kameran behovs till annat)."""
    _AVBRYT.set()


def avbrott_begart() -> bool:
    """Ar en korning ombedd att sluta ta bilder?"""
    return _AVBRYT.is_set()


# Hur manga bilder korningen haller i minnet samtidigt.
#
# Bilderna behovs for att sla ihop lika sidor och vaga dem i rostningen, men
# bara de sista: vardet letas upp strax fore korningens slut och en sida star i
# 10-12 s. Utan tak samlar en korning som aldrig hittar vardet bilder under hela
# fonstret (WINDOW_S, 30 min) - utsnitt + JPEG ar ~250 kB per bild, alltsa
# ~300 MB for 1 200 bilder - och da tar minnet slut i LXC:n (512 MB) och
# tjansten dodas av OOM-killern mitt i korningen. Uppmatt 2026-09-27: precis sa
# hande det, flera ganger i rad, nar kameran hade flyttat sig nagra pixlar och
# ingen sida gick att lasa. 200 bilder = ~5 minuter = ~50 MB, och displayens
# varv ar ~1 minut, sa spolttidssidan (02:00) finns kvar i bufferten anda.
MAX_BUFFERED_FRAMES = 200

# Hur manga bilder en grupp maste vila pa for att raknas som en SIDA pa displayen
# och inte som en toning mellan tva sidor. Nar vardet halls kvar star displayen
# stilla i 10-12 s, och da blir hela sidan EN grupp pa 14-20 bilder, medan en
# toning bara ger en eller ett par bilder. Uppmatt pa korningarna
# captures/runs/20260920_2101-2108: vardesidan 14-20 bilder, toningarna 1 bild.
PAGE_MIN_FRAMES = 3

# Hur manga bilder pa vardesidan som behovs innan vi vet att den ar fangad.
# Displayen visar vardet strax efter att den visat spolttiden (02:00), och
# vardet star stilla i 10-12 s. Med en bild varannan sekund blir det nagra
# bilder - och de behover inte komma direkt efter varandra, for en enstaka
# bild mitt i ett sidbyte kan bli fel utan att vardet ar ett annat.
READY_FRAMES = 3

# Hur manga bilder av displayens spolningssida som behovs for att korningen ska
# saga att en spolning pagar. Sidan (ett streck i den andra positionen) star
# stilla i 10-12 s per varv, alltsa 6-8 bilder - tre racker for att en toning
# inte ska forvaxlas med en spolning.
SPOLNING_MIN_FRAMES = 3

# Sa manga bilder av spolningssidan och korningen slutar titta. Under en
# spolning visar displayen aldrig spolttiden 02:00 - bara klockan och
# strecksidan - sa vakten som vantar pa 02:00 och vardet efter den slar aldrig
# till. Utan den har gransen tittade korningen hela WINDOW_S (30 min) och sade
# forst sedan att en spolning pagick. Dubbla SPOLNING_MIN_FRAMES, sa att
# rostningen efterat ocksa ser spolningen; det ar ett drygt varv (~20 s).
SPOLNING_STOP_FRAMES = 6

# Spolttidssidan (02:00) visas en gang per varv, ungefar varje minut. Har den
# inte synts pa tre minuter hjalper det inte att titta resten av WINDOW_S:
# antingen spolar pumpen (da visas den inte alls) eller sa har kameran flyttat
# sig och rutnatet inte kanner igen den. I bada fallen ar det battre att sluta
# och lata autokalibreringen forsoka med bilderna vi har.
UTAN_SPOLTTID_S = 180.0

# Hur ofta tjansten tittar efter andrade installningar medan den vantar (s).
# Kort nog att en andring i granssnittet marks direkt, langt nog att inte lasa
# om .env i tid och otid.
VANTE_STEG_S = 15.0


class ReadyTracker:
    """Haller reda pa om vardesidan efter spolttiden har synts i bilderna.

    Displayen visar sina sidor i samma ordning hela tiden:

        klockan  ->  spolttiden 02:00  ->  VARDET  ->  flodet  ->  klockan ...

    Vardet vi vill ha ar alltsa sidan som kommer direkt efter 02:00 - varje
    varv, hela dygnet. Korningen tittar darfor pa displayen tills den visat
    02:00 OCH vardesidan efter den synts nagra bilder i rad. Da ar saken klar
    och lasningen kan sluta: vardet star stilla i 10-12 s, och det andras inte
    igen forran nasta spolning.
    """

    def __init__(self, frames: int = READY_FRAMES) -> None:
        self.frames = frames
        self.saw_recharge = False
        self.value: str | None = None
        self.counts: Counter[str] = Counter()

    @property
    def streak(self) -> int:
        """Hur manga bilder det vanligaste vardet vilar pa."""
        return max(self.counts.values(), default=0)

    def feed(self, reading: Reading) -> bool:
        """Raknar in en bild och svarar pa om vardet ar fangat."""
        if is_recharge_page(reading):
            # Spolttiden visar att ett nytt varv borjar: vardet kommer efter den.
            self.saw_recharge = True
            self.value = None
            self.counts.clear()
            return False

        if not self.saw_recharge or not reading.ok or reading.confidence <= 0.0:
            return False

        if not reading.value:
            return False

        # Bilderna behover inte komma direkt efter varandra: en enstaka bild mitt
        # i ett sidbyte kan lasta fel utan att vardet ar ett annat.
        self.counts[reading.value] += 1
        self.value, antal = self.counts.most_common(1)[0]
        return antal >= self.frames


def is_recharge_page(reading: Reading) -> bool:
    """Visar den har lasningen spolttidssidan (displayens 02:00)?"""
    return (reading.value or "").strip() == "0200"


def has_recharge_page(readings: list[Reading]) -> bool:
    """Syntes spolttidssidan (displayens 02:00) i den har korningen?"""
    return any(is_recharge_page(reading) for reading in readings)


def voting_targets(readings: list[Reading]) -> tuple[list[Reading], str]:
    """Vilka lasningar som far ligga till grund for rostningen, och varfor inte fler.

    Returnerar lasningarna och en anteckning. En tom lista betyder att inget
    varde far publiceras: antingen syntes spolttidssidan bara sist i fonstret,
    eller sa stod vardesidan dar utan att ga att lasa. Flodessidan ser precis
    likadan ut som vardesidan for avlasaren, och den kommer efterat - den far
    aldrig publiceras i stallet.
    """
    target, unreadable = _voting_targets(readings)
    if target:
        return target, ""
    if unreadable:
        return [], (
            "vardesidan stod dar men gick inte att lasa, och flodessidan som foljer"
            " gar inte att skilja fran den - inget varde publiceras"
        )
    if has_recharge_page(readings):
        return [], (
            "spolttidssidan syntes bara sist i fonstret, sa ingen vardesida kom efter"
            " den - vardet och flodet gar inte att skilja at"
        )
    return list(readings), ""


def far_publicera(readings: list[Reading], *, avbruten: bool) -> tuple[bool, str]:
    """Far den har korningen publicera ett varde alls?

    En korning som granssnittet avbrot (for att kalibrera) har inte sett ett
    helt varv. Utan spolttidssidan (displayens 02:00) gar vardesidan och
    flodessidan inte att skilja at - bada kan visa 0.00 - sa da far inget varde
    publiceras. Uppmatt 2026-09-27: ett avbrott efter 13 bilder publicerade
    0.00 som varde.
    """
    if avbruten and not has_recharge_page(readings):
        return False, (
            "korningen avbruten innan spolttidssidan syntes - vardet och flodet gar"
            " inte att skilja at, sa inget varde publiceras"
        )
    return True, ""


def readings_after_recharge(readings: list[Reading]) -> list[Reading]:
    """Lasningarna pa vardesidan som foljer pa spolttidssidan (displayens 02:00).

    Vardet som ska ut visas strax efter att pumpen slar om till spolning. Resten
    av dygnet vaxlar displayen mellan klockan, spolttiden, vardet och flodet -
    och bada vardesidorna ser likadana ut for avlasaren, sa det ar bara
    ordningen i varvet som skiljer dem at. Vardet kommer forst.

    Tva saker gjorde att en korning tappade vardet fastan det syntes i bilderna:

    * En toning mellan tva sidor blir en egen liten grupp. Lastes den som ett
      annat varde kapade den svepet direkt, och den stora gruppen med ratt varde
      kom aldrig med i rostningen. (Korningen 21:01: en bild lastes som '0891',
      och de 14 bilderna pa 0.91 forsvann.)
    * Vardesidan kan delas i flera grupper nar displayen flimrar. Da vager bara
      en av dem, och en grupp pa en enda bild nar inte upp i MIN_AGREEMENT.
      (Korningen 21:05: sidan la i grupper om 1+1+1+1+15 bilder, och bara den
      sista fick ligga till grund.)

    Sidan letas darfor upp i tva steg: forst VARDET - fran den forsta grupp som
    vilar pa tillrackligt manga bilder for att vara en sida och inte en toning -
    och sedan ALLA lasningar med det vardet, sa att hela sidan vager.

    Returnerar en tom lista om spolttidssidan inte syntes i korningen - da far
    hela korningen ligga till grund for rostningen i stallet.
    """
    return _voting_targets(readings)[0]


def _voting_targets(readings: list[Reading]) -> tuple[list[Reading], bool]:
    """Rostningsunderlaget, och om vardesidan stod dar utan att kunna lasas."""
    anchors = [index for index, reading in enumerate(readings) if is_recharge_page(reading)]
    if not anchors:
        return [], False

    chosen: list[Reading] = []
    seen: set[int] = set()
    unreadable = False

    for index in anchors:
        page, blocked = _value_page_window(readings, index)
        unreadable = unreadable or blocked
        if not page:
            continue
        value = _page_value(readings, page)
        if value is None:
            continue
        for position in page:
            if readings[position].value == value and position not in seen:
                seen.add(position)
                chosen.append(readings[position])

    return chosen, unreadable


def _value_page_window(readings: list[Reading], anchor: int) -> tuple[list[int], bool]:
    """Index for vardelasningarna efter spolttidssidan, fram till nasta tidssida.

    Tidssidor mellan spolttiden och vardet hoppas over: flera grupper med 02:00 i
    rad ar samma sida delad av flimmer, och da visar displayen anda vardesidan
    harnast. Forst nar vardelasningarna borjat marker en tidssida att svepet ar
    slut.

    En grupp som varken ar en tidssida eller en last vardesida ar antingen en
    toning (en bild) eller en sida som inte gick att lasa (manga bilder). Den
    senare ar vardesidan - korningen 17:14 matte 15 bilder pa vardet 0.64 till
    konfidens 0.00, och rostningen fortsatte till flodessidan och publicerade
    0.00. Da ar det battre att inget varde publiceras, och det sags de av att
    `blocked` returneras.
    """
    window: list[int] = []
    for position in range(anchor + 1, len(readings)):
        kind = page_kind(readings[position])
        if kind == "tid":
            if window:
                break
            continue
        if kind == "varde":
            window.append(position)
            continue
        if not window and max(1, readings[position].weight) >= PAGE_MIN_FRAMES:
            return window, True
    return window, False


def _page_value(readings: list[Reading], window: list[int]) -> str | None:
    """Vardet pa den sida fonstret visar forst.

    Fonstret borjar direkt efter spolttidssidan, sa den FORSTA sidan dar ar
    vardet vi vill ha. Tva saker gjorde det svarare an det later:

    * En toning mitt i ett sidbyte blir en egen liten grupp, och kan lasas som
      ett varde som inte finns pa displayen.
    * Displayen flimrar, sa en och samma sida kan bli flera grupper - ibland
      bara tva bilder i varje.

    Vikten raknas derfor ihop per varde: det forsta vardet vars grupper
    tillsammans vilar pa tillrackligt manga bilder ar sidan. Da kan flodet, som
    kommer efterat, aldrig ta over - och korningen kan sluta sa snart vardet ar
    fangat utan att riskera att fa flodets 0.00 i stallet.
    """
    if not window:
        return None

    vikt: dict[str, int] = {}
    for position in window:
        value = readings[position].value
        if not value:
            continue
        vikt[value] = vikt.get(value, 0) + max(1, readings[position].weight)
        if vikt[value] >= PAGE_MIN_FRAMES:
            return value

    # Ingen grupp blev stor nog (ett kort fonster): da ar ordningen i sidvarvet
    # enda ledtraden.
    return readings[window[0]].value


def _page_value_av(target: list[Reading]) -> str | None:
    """Vardet pa den rostade vardesidan (den tyngsta gruppen)."""
    vikt: Counter[str] = Counter()
    for reading in target:
        if reading.value:
            vikt[reading.value] += max(1, reading.weight)
    if not vikt:
        return None
    return vikt.most_common(1)[0][0]


def flow_targets(readings: list[Reading], value: str | None) -> tuple[list[Reading], str]:
    """Flodessidan: sidan efter vardesidan i varvet.

    Displayen visar sina sidor i samma ordning hela tiden:

        klockan  ->  spolttiden 02:00  ->  VARDET  ->  flodet  ->  klockan ...

    Flodet star alltsa direkt efter vardet, och bada sidorna ser likadana ut for
    avlasaren - bara ordningen skiljer dem at. Matt 2026-09-26: vardet '037' i
    6-8 bilder, sedan '000' i 7 bilder, sedan klockan '1223', sedan spolttiden
    '0200'. Bada vardesidorna gick att lasa med hog konfidens (flodets '000' gav
    0.73-0.78), sa det ar ordningen som avgor.

    Returnerar lasningarna pa flodessidan och en anteckning. Tom lista betyder
    att flodessidan inte syntes eller inte gick att lasa - da publiceras inget
    flode: ett felaktigt flode skulle kunna se ut som ett lackage och larma i
    onodan.
    """
    if not value:
        return [], "inget varde att jamfora med"

    varde_sist: int | None = None
    for position, reading in enumerate(readings):
        if reading.value == value and page_kind(reading) == "varde":
            varde_sist = position
    if varde_sist is None:
        return [], "vardesidan hittades inte i bilderna"

    for position in range(varde_sist + 1, len(readings)):
        reading = readings[position]
        kind = page_kind(reading)
        if kind == "tid":
            # Klockan eller spolttiden: varvet har gatt vidare forbi flodet.
            return [], "ingen flodessida i bilderna"
        if kind != "varde" or not reading.value or reading.value == value:
            continue
        return _page_readings(readings, position, reading.value), ""

    return [], "ingen flodessida i bilderna"


def _page_readings(readings: list[Reading], start: int, value: str) -> list[Reading]:
    """Alla grupper fran `start` som visar samma sida (den kan vara delad av flimmer)."""
    sida: list[Reading] = []
    for reading in readings[start:]:
        if sida and page_kind(reading) == "tid":
            break
        if reading.value == value:
            sida.append(reading)
    return sida


def _safe_name(value: str | None) -> str:
    """Gor om ett last varde till nagot som gar att anvanda i ett filnamn.

    Windows tillater inte tecken som '?' och ':' i filnamn, och ett osakert
    varde kan innehalla precis vad som helst.
    """
    cleaned = re.sub(r"[^0-9A-Za-z._-]", "", value or "")
    return cleaned or "x"


def _failure_reason(readings: list[Reading], min_confidence: float, *, note: str = "") -> str:
    if not readings:
        return "inga bilder kunde tas"
    if note:
        return note
    total = sum(max(1, r.weight) for r in readings)
    usable = [r for r in readings if r.ok]
    if not usable:
        return f"inget varde kunde lasas i {total} bilder"
    return (
        f"for fa eniga lasningar (basta varde {max(r.confidence for r in usable):.2f} "
        f"mot kravet {min_confidence:.2f})"
    )


def main() -> int:
    """Kor en gang direkt - bra for att testa: python pipeline.py --nu"""
    import argparse

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")

    parser = argparse.ArgumentParser(description="Nattlig lasning av vattenkameran")
    parser.add_argument("--nu", action="store_true", help="kor direkt i stallet for att vanta")
    parser.add_argument("--sekunder", type=float, help="hur lange vi laser")
    parser.add_argument("--utan-lampa", action="store_true", help="rör inte lampan")
    args = parser.parse_args()

    cfg = load_config()
    runner = NightlyRunner(cfg, use_lamp=not args.utan_lampa)

    if args.nu:
        summary = runner.run_once(duration_s=args.sekunder)
        print(summary.to_json())
    else:
        runner.run_forever()
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
