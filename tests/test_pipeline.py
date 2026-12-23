"""Tester for den nattliga korningen.

Det som provas har ar vilka lasningar som far ligga till grund for rostningen:
vardet som ska ut visas strax efter att pumpen slar om till spolning, och resten
av fonstret visar displayen sina andra sidor.

Kor:  .venv/Scripts/python.exe -m pytest tests -q
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

import pipeline
import spolningar
from config import ReaderConfig, RunConfig
from display_reader import Calibration, Reading, consensus
from tests.test_spolningar import spolningssida
from pipeline import (
    _page_value_av,
    far_publicera,
    flow_targets,
    has_recharge_page,
    page_kind,
    readings_after_recharge,
    voting_targets,
)
from segments import DecodeResult


def cell(char: str) -> DecodeResult:
    return DecodeResult(
        char=char, confidence=0.9 if char != " " else 0.9, error=0.0, second_error=1.0, segment_values={}
    )


def reading(value: str, *, digits: list[str], confidence: float, bilder: int = 1) -> object:
    from display_reader import Reading

    result = Reading(
        value=value,
        confidence=confidence,
        digits=[cell(char) for char in digits],
        timestamp=0.0,
        boxes=[],
    )
    # Antalet bilder gruppen vilar pa - det ar sa mycket en sida vager i rostningen.
    result.weight = bilder
    return result


def spoltid(bilder: int = 1) -> object:
    """Displayens 02:00-sida: alla fyra positioner tands."""
    return reading("0200", digits=list("0200"), confidence=0.0, bilder=bilder)


def varde(text: str, confidence: float = 0.7, bilder: int = 1) -> object:
    """En vardesida: vardet i position 2-4, den forsta slackt."""
    return reading(text, digits=[" ", *text], confidence=confidence, bilder=bilder)


def toning(text: str, confidence: float = 0.5) -> object:
    """En enstaka bild mitt i ett sidbyte: ett varde som inte finns pa displayen."""
    return varde(text, confidence, bilder=1)


def annan_tidssida(text: str, bilder: int = 1) -> object:
    return reading(text, digits=list(text), confidence=0.0, bilder=bilder)


def flodes_sida(text: str = "000", confidence: float = 0.75, bilder: int = 7) -> object:
    """Displayens flodessida.

    Den ser likadan ut som vardesidan for avlasaren - vardet i position 2-4 med
    den forsta slackt - och bada kan lasas med hog konfidens. Det ar bara
    ordningen i varvet som skiljer dem at. Matt 2026-09-26: vardet '037' i 6-8
    bilder, sedan '000' i 7 bilder, sedan klockan '1223', sedan spolttiden.
    """
    return varde(text, confidence, bilder=bilder)


def test_flodet_ar_sidan_efter_vardet() -> None:
    """Varvet ar klockan -> 02:00 -> vardet -> flodet, och flodet lases sist."""
    svep = [
        varde("037", bilder=6),
        flodes_sida("000"),
        annan_tidssida("1223", bilder=8),
        spoltid(bilder=7),
        varde("037", bilder=8),
        flodes_sida("000", bilder=4),
    ]

    sida, note = flow_targets(svep, "037")

    assert note == ""
    assert {item.value for item in sida} == {"000"}
    # Flodet far aldrig bli vardet: det som rostas fram ar fortfarande 037.
    assert _page_value_av(voting_targets(svep)[0]) == "037"


def test_annat_flode_an_noll_lases_ocksa() -> None:
    """Kor pumpen star det ett varde pa flodessidan - da ska det med."""
    svep = [
        annan_tidssida("1223", bilder=6),
        spoltid(bilder=6),
        varde("035", bilder=7),
        flodes_sida("124", bilder=6),
        annan_tidssida("1224", bilder=6),
    ]

    sida, note = flow_targets(svep, "035")

    assert note == ""
    assert {item.value for item in sida} == {"124"}


def test_inget_flode_nar_sidan_inte_syntes() -> None:
    """Hellre inget flode an ett gissat: ett felaktigt flode ser ut som lackage."""
    svep = [varde("037", bilder=8), annan_tidssida("1223", bilder=8), spoltid(bilder=7)]

    sida, note = flow_targets(svep, "037")

    assert sida == []
    assert "ingen flodessida" in note


def test_inget_flode_nar_sidan_ar_olasbar() -> None:
    """En grupp pa manga bilder som inte gick att lasa ar en sida - inte ett flode."""
    svep = [
        varde("037", bilder=8),
        varde("000", confidence=0.0, bilder=15),
        annan_tidssida("1223", bilder=6),
    ]

    sida, note = flow_targets(svep, "037")

    assert sida == []
    assert note


def test_page_kind_skiljer_tidssida_fran_vardesida() -> None:
    assert page_kind(spoltid()) == "tid"
    assert page_kind(annan_tidssida("1832")) == "tid"
    assert page_kind(varde("116")) == "varde"


def test_valjer_vardet_som_kommer_efter_spolttidssidan() -> None:
    readings = [
        varde("037"),  # vardesida som visas innan spolningen
        spoltid(),
        varde("116"),  # vardet efter 02:00 - det som ska ut
        annan_tidssida("0800"),
    ]
    chosen = readings_after_recharge(readings)

    assert [item.value for item in chosen] == ["116"]


def test_hoppar_over_en_tidssida_mellan_spolttid_och_varde() -> None:
    readings = [spoltid(), annan_tidssida("0800"), varde("116")]
    assert [item.value for item in readings_after_recharge(readings)] == ["116"]


def test_utan_spolttidssida_rostas_inget_bort() -> None:
    # Sa lange displayen inte visat 02:00 far hela korningen ligga till grund.
    readings = [varde("037"), varde("116")]
    assert readings_after_recharge(readings) == []


def test_tva_omgangar_ger_tva_roster_for_samma_varde() -> None:
    # Displayen vaxlar i cykler: spolttid -> varde -> annan sida -> spolttid ...
    readings = [
        spoltid(),
        varde("116"),
        annan_tidssida("0800"),
        spoltid(),
        varde("116"),
        varde("037"),
    ]
    chosen = readings_after_recharge(readings)

    assert [item.value for item in chosen] == ["116", "116"]


def test_samma_vardesida_raknas_bara_en_gang() -> None:
    # Flera spolttidssidor i rad pekar pa samma vardesida. Utan det skyddet
    # skulle en enda grupp bilder kunna vaga hur tungt som helst.
    readings = [spoltid(), spoltid(), spoltid(), varde("116")]
    chosen = readings_after_recharge(readings)

    assert [item.value for item in chosen] == ["116"]


def test_flodet_efter_vardet_rostas_inte() -> None:
    # Sidvarvet pa displayen ar klockan -> spolttiden -> vardet -> flodet.
    # Vardet (0.91) och flodet (0.00) ser likadana ut for avlasaren, sa bara
    # ordningen i varvet skiljer dem at.
    readings = [
        spoltid(),
        varde("091"),
        varde("000"),
        annan_tidssida("2050"),
        spoltid(),
        varde("091"),
        varde("000"),
    ]
    assert [item.value for item in readings_after_recharge(readings)] == ["091", "091"]


def test_spolttidssidan_sist_ger_ingen_rostning() -> None:
    # Fonstret tog slut mitt i sidvarvet: da finns ingen vardesida efter
    # spolttidssidan, och flodet far inte publiceras som vardet. Bättre att
    # inget varde kommer ut an att 0.00 kommer ut som om det vore vardet.
    readings = [varde("091"), varde("000"), spoltid()]
    target, note = voting_targets(readings)

    assert target == []
    assert "skilja" in note
    assert has_recharge_page(readings)


def test_utan_spolttidssida_rostas_hela_fonstret() -> None:
    # En manuell lasning pa dagen kan sakna spolttidssidan. Da finns ingen
    # ordning att ga efter, och hela fonstret far ligga till grund.
    readings = [varde("091"), varde("091"), varde("091")]
    target, note = voting_targets(readings)

    assert target == readings
    assert note == ""
    assert not has_recharge_page(readings)


def test_vardesidan_efter_spolttiden_valjs_av_korningen() -> None:
    readings = [spoltid(), varde("091"), varde("000")]
    target, note = voting_targets(readings)

    assert [item.value for item in target] == ["091"]
    assert note == ""


def test_hela_vardesidan_vags_samman_aven_om_den_ar_delad() -> None:
    # Displayen tonar in sidan, sa grupperingen delar den i flera grupper: nagra
    # enstaka bilder forst och en stor grupp sedan. Alla bilder pa vardesidan
    # maste vaga, annars kan en grupp pa en enda bild bli den enda rosten - och
    # da nar rostningen inte upp i MIN_AGREEMENT och inget varde publiceras.
    readings = [
        spoltid(),
        varde("090", 0.6),
        varde("090", 0.6),
        varde("090", 0.6),
        varde("090"),
        varde("000"),
        varde("000"),
    ]
    target, note = voting_targets(readings)

    assert [item.value for item in target] == ["090", "090", "090", "090"]
    assert note == ""


def test_toningen_fore_vardesidan_kapar_inte_svepet() -> None:
    # Korningen 21:01, ordagrant: spolttiden, en enstaka bild som lastes som
    # '0891', och sedan 14 bilder pa 0.91. Den gamla rostningen tog den forsta
    # lasningen som "sidan", och da tog svepet slut dar - vardet tappades och
    # bara flodet blev kvar. En sida vilar pa manga bilder; en toning gor det inte.
    readings = [
        varde("037", bilder=7),  # vardesidan fore spolningen
        spoltid(bilder=14),
        annan_tidssida("0891"),  # toningen mellan tva sidor
        varde("091", 0.72, bilder=14),
        varde("000", bilder=15),  # flodet efter vardet
    ]
    target, note = voting_targets(readings)

    assert [item.value for item in target] == ["091"]
    assert target[0].weight == 14
    assert note == ""


def test_en_toning_som_lasts_som_vardesida_ar_inte_en_sida() -> None:
    # Samma sak nar toningen lastes som en vardesida (forsta positionen slackt):
    # den vilar pa en bild och far inte bestamma vardet.
    readings = [
        spoltid(bilder=15),
        toning("099"),
        varde("091", 0.8, bilder=14),
        varde("000", bilder=15),
    ]
    target, note = voting_targets(readings)

    assert [item.value for item in target] == ["091"]
    assert note == ""


def test_hela_sidan_vager_nar_flimret_delat_den() -> None:
    # Korningen 21:05: vardesidan lag i grupper om 1+1+1+1+15 bilder. Bara den
    # storsta gruppen fick ligga till grund, och da nadde rostningen inte upp i
    # MIN_AGREEMENT - trots att 19 bilder visade samma varde.
    readings = [
        spoltid(bilder=15),
        varde("090", 0.64, bilder=1),
        varde("090", 0.64, bilder=1),
        varde("090", 0.65, bilder=1),
        varde("090", 0.65, bilder=1),
        varde("090", 0.64, bilder=15),
        varde("000", bilder=6),
        annan_tidssida("2100", bilder=7),
    ]
    target, note = voting_targets(readings)

    assert sum(item.weight for item in target) == 19
    assert note == ""

    result = consensus(target, min_agreement=3, min_confidence=0.35, decimals=2)
    assert result.value == "090"
    assert result.numeric == 0.90
    assert result.votes == 19


def test_flodessidan_efter_vardet_kommer_inte_med() -> None:
    # Sahar sag korningen 21:08 ut: spolttiden delad i manga grupper, vardet i en
    # stor grupp, och flodet efterat. Bara vardet far rostas fram.
    readings = [
        annan_tidssida("2103", bilder=15),
        *[spoltid() for _ in range(15)],
        varde("090", 0.79, bilder=20),  # vardet - 20 bilder, sidan star stilla
        varde("000", bilder=15),  # flodet
        annan_tidssida("2104", bilder=7),
    ]
    target, note = voting_targets(readings)

    assert [item.value for item in target] == ["090"]
    assert target[0].weight == 20
    assert note == ""


def test_olasbar_vardesida_ger_inget_varde() -> None:
    # Korningen 17:14: vardesidan stod stilla i 15 bilder men kunde inte lasas -
    # siffran 4 skiljdes inte fran 9 och sidan fick konfidens 0.00. Da fortsatte
    # rostningen till flodessidan och publicerade 0.00 som om det vore vardet.
    # En sida som star stilla ar vardesidan, aven nar den inte kan lasas, sa
    # nagot varde ska inte publiceras.
    readings = [
        spoltid(bilder=15),
        reading("084", digits=[" ", "0", "8", "4"], confidence=0.0, bilder=15),
        varde("000", bilder=15),
    ]
    target, note = voting_targets(readings)

    assert target == []
    assert "lasa" in note
    assert readings_after_recharge(readings) == []


def test_enstaka_olasbar_bild_stoppar_inte_rostningen() -> None:
    # En toning kan ocksa bli en bild som inte gar att tolka. En enstaka bild ar
    # inte en sida, och den far inte hindra vardet som kommer efterat.
    readings = [
        spoltid(bilder=15),
        reading("084", digits=[" ", "0", "8", "4"], confidence=0.0),
        varde("091", 0.72, bilder=14),
        varde("000", bilder=15),
    ]
    target, note = voting_targets(readings)

    assert [item.value for item in target] == ["091"]
    assert note == ""


# --- Minnet under en korning ---------------------------------------------


class FejkKamera:
    """Kamera som svarar sa fort den tillfragas - och raknar bilderna."""

    def __init__(self) -> None:
        self.tagna = 0

    def snapshot(self) -> SimpleNamespace:
        self.tagna += 1
        return SimpleNamespace(image=np.zeros((8, 8, 3), dtype=np.uint8), jpeg=b"bild")


class FejkKameraMedAvbrott(FejkKamera):
    """Kamera som ber korningen sluta ta bilder efter nagra stycken.

    Sa gor granssnittet nar det ska kalibrera om: kameran svarar bara en i taget.
    """

    def __init__(self, efter: int = 5) -> None:
        super().__init__()
        self.efter = efter

    def snapshot(self) -> SimpleNamespace:
        if self.tagna >= self.efter:
            pipeline.begar_avbrott()
        return super().snapshot()


def fejkad_korning(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    kamera: FejkKamera,
    *,
    duration_s: float = 0.5,
    lasare: object = None,
) -> tuple[object, dict[str, int]]:
    """Kor bildslingan utan kamera, nat eller vantan - och returnerar vad den sag."""
    monkeypatch.setattr(pipeline.NightlyRunner, "__init__", lambda self, cfg, **kw: None)
    instans = pipeline.NightlyRunner(None)
    instans.cfg = SimpleNamespace(
        run=RunConfig(window_s=1.0, interval_s=0.0, save_frames=False, read_flow=False),
        reader=ReaderConfig(),
    )
    instans.calibration = SimpleNamespace(roi=(0, 0, 8, 8))
    instans.similarity_threshold = 8.0
    instans.camera = kamera

    # En bild som aldrig gar att lasa: korningen letar vidare hela tiden.
    olasbar = Reading(value="", confidence=0.0, digits=[], timestamp=0.0, boxes=[], ok=False)
    monkeypatch.setattr(pipeline, "crop_roi", lambda *a, **kw: np.zeros((8, 8), dtype=np.uint8))
    monkeypatch.setattr(pipeline, "image_from_crop", lambda *a, **kw: np.zeros((8, 8, 3), dtype=np.uint8))
    monkeypatch.setattr(pipeline, "read_image", lasare or (lambda *a, **kw: olasbar))

    sedda: dict[str, int] = {}

    def grupper(crops: object, threshold: float) -> list[list[int]]:
        sedda["antal"] = len(crops)  # type: ignore[arg-type]
        return []

    monkeypatch.setattr(pipeline, "group_similar", grupper)

    # Varje korning borjar med en ren flagga (som run_once gor).
    pipeline._AVBRYT.clear()  # noqa: SLF001 - flaggan ar sjalva saken har
    pipeline.NightlyRunner._capture_and_read(
        instans, duration_s=duration_s, frames_dir=tmp_path, stop_when_ready=True
    )
    return instans, sedda


def test_korningen_haller_bara_de_sista_bilderna_i_minnet(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """En korning som aldrig hittar vardet far inte samla bilder hela fonstret.

    Bilderna behovs for att sla ihop lika sidor och vaga dem i rostningen, men
    bara de sista. Utan tak vaxer minnet med hela fonstret (WINDOW_S, 30 min,
    ~250 kB per bild) och containern - 512 MB - dor av OOM-killern mitt i
    korningen. Uppmatt 2026-09-27: exakt sa hande det, flera ganger i rad, nar
    kameran hade flyttat sig och ingen sida gick att lasa.
    """
    kamera = FejkKamera()

    instans, sedda = fejkad_korning(monkeypatch, tmp_path, kamera)

    assert kamera.tagna > pipeline.MAX_BUFFERED_FRAMES, "for fa bilder i testet"
    assert sedda["antal"] == pipeline.MAX_BUFFERED_FRAMES, (
        "bufferten vaxer med fonstret - minnet tar slut i containern"
    )
    assert pipeline.MAX_BUFFERED_FRAMES >= 100, "for kort buffert for en hel sida"


def test_avbruten_korning_publicerar_inget_utan_spolttidssidan() -> None:
    """Utan 02:00 gar vardet och flodet inte att skilja at.

    Granssnittet avbryter en korning nar det ska kalibrera (kameran svarar bara
    en i taget). Uppmatt 2026-09-27: en korning som avbrots efter 13 bilder
    publicerade flodessidan 0.00 som varde, for utan spolttidssidan rostade den
    om hela fonstret.
    """
    utan_spolttid = [flodes_sida("000", bilder=6), annan_tidssida("1353", bilder=7)]

    far, notis = far_publicera(utan_spolttid, avbruten=True)

    assert far is False, "flodessidan far inte bli vardet"
    assert "spolttidssidan" in notis

    # Avbrott EFTER spolttidssidan: vardet ar redan fangat och far publiceras.
    med_spolttid = [spoltid(bilder=3), varde("130", 0.75, bilder=10), flodes_sida("000", bilder=2)]
    assert far_publicera(med_spolttid, avbruten=True)[0] is True

    # Ingen avbrott alls: som forut.
    assert far_publicera(utan_spolttid, avbruten=False)[0] is True


def test_korningen_slapper_kameran_nar_granssnittet_ber_om_det(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Kameran svarar bara en i taget - en korning som letar forgaves maste slappa.

    Tva samtidiga pollningar ger 'Connection aborted', och da tar bade
    kalibreringen och lasningen dubbelt sa lang tid (matt 2026-09-27).
    """
    kamera = FejkKameraMedAvbrott(efter=5)

    instans, _sedda = fejkad_korning(monkeypatch, tmp_path, kamera, duration_s=30.0)

    assert pipeline.avbrott_begart() is True
    # Slingan slutade nar flaggan sattes i stallet for att mala hela fonstret.
    assert kamera.tagna < 20, f"korningen tog {kamera.tagna} bilder trots avbrottet"
    pipeline._AVBRYT.clear()  # noqa: SLF001 - stadar efter testet


# --- En missad korning far inte slacka vardet ---------------------------------


def korning(
    *, value: str | None, numeric: float | None, finished: str, error: str = ""
) -> pipeline.RunSummary:
    """En korning att skriva till latest.json."""
    return pipeline.RunSummary(
        version="0.28.0",
        started=finished,
        finished=finished,
        frames_taken=38,
        frames_readable=38,
        value=value,
        numeric=numeric,
        votes=10 if value else 0,
        confidence=0.6 if value else 0.0,
        lamp_used=False,
        error=error,
    )


def las_status(fil: Path) -> dict:
    return json.loads(fil.read_text(encoding="utf-8"))


def test_missad_korning_slacker_inte_vardet(tmp_path: Path) -> None:
    """En korning som missar far inte gora vardet tomt i granssnittet eller HA.

    Uppmatt 2026-09-29 06:35: en enda korning gav "for fa eniga lasningar" och
    da skrevs latest.json med value=null. Vardet blev "-" i granssnittet och
    sensor.vatten_kamera_niva blev unknown i Home Assistant - trots att tjansten
    matte bra (129 av 131 korningar det dygnet). Vardet ska sta kvar, och den
    missade korningen ska synas i senaste_forsok i stallet.
    """
    fil = tmp_path / "latest.json"
    pipeline.write_status(
        korning(value="052", numeric=0.52, finished="2026-09-29T06:24:12"),
        decimals=2,
        path=fil,
    )

    pipeline.write_status(
        korning(
            value=None,
            numeric=None,
            finished="2026-09-29T06:35:12",
            error="for fa eniga lasningar (basta varde 0.42 mot kravet 0.35)",
        ),
        decimals=2,
        path=fil,
    )

    data = las_status(fil)
    assert data["value"] == "052", "vardet slocknade nar en korning missade"
    assert data["numeric"] == 0.52
    assert data["display"] == "0.52"
    assert data["read_at"] == "2026-09-29T06:24:12", "tiden ska hora till vardet"
    assert data["ok"] is True
    assert data["lasning_ok"] is False, "senaste forsoket ska synas"
    assert data["senaste_forsok"]["ok"] is False
    assert data["senaste_forsok"]["read_at"] == "2026-09-29T06:35:12"
    assert "eniga" in data["senaste_forsok"]["error"]
    assert data["error"] == "", "felet hor till forsoket, inte till vardet"


def test_nytt_varde_byter_ut_det_gamla(tmp_path: Path) -> None:
    """Bara ett nytt varde far byta ut det gamla."""
    fil = tmp_path / "latest.json"
    pipeline.write_status(
        korning(value="052", numeric=0.52, finished="2026-09-29T06:24:12"),
        decimals=2,
        path=fil,
    )

    pipeline.write_status(
        korning(value="051", numeric=0.51, finished="2026-09-29T06:45:12"),
        decimals=2,
        path=fil,
    )

    data = las_status(fil)
    assert data["value"] == "051"
    assert data["read_at"] == "2026-09-29T06:45:12"
    assert data["lasning_ok"] is True
    assert data["senaste_forsok"]["ok"] is True


def test_missad_forsta_korning_ger_inget_varde(tmp_path: Path) -> None:
    """Utan ett tidigare varde finns inget att visa - da ar vardet tomt."""
    fil = tmp_path / "latest.json"
    pipeline.write_status(
        korning(
            value=None,
            numeric=None,
            finished="2026-09-29T06:35:12",
            error="for fa eniga lasningar",
        ),
        path=fil,
    )

    data = las_status(fil)
    assert data["value"] is None
    assert data["ok"] is False
    assert data["lasning_ok"] is False
    assert "eniga" in data["error"], "utan varde maste felet star har"


def test_statusen_sager_vilket_som_ar_vardet_och_vilket_som_ar_forsoket() -> None:
    """Nycklarna maste finnas aven nar korningen gick bra."""
    status = korning(value="052", numeric=0.52, finished="2026-09-29T06:24:12").to_status(
        unit="l", decimals=2
    )

    assert status["ok"] is True
    assert status["lasning_ok"] is True
    assert status["senaste_forsok"]["ok"] is True
    assert status["senaste_forsok"]["read_at"] == "2026-09-29T06:24:12"
    assert status["display"] == "0.52"


# --- Autokalibrering ---------------------------------------------------------
#
# Kameran kan rubbas nagra pixlar (t.ex. vid saltpafyllning), och da pekar
# matfonstren utanfor siffrorna. Da ska korningen mata om rutnatet ur sina egna
# bilder - men bara spara det om det nya rutnatet faktiskt ger ett varde.

# Rutnatet fore och efter en typisk rubbning: 8 px at vanster och 6 px upp.
GAMLA_RUTOR = [(30, 10, 70, 50), (80, 14, 120, 54), (130, 18, 170, 58), (180, 22, 220, 62)]
NYA_RUTOR = [(22, 4, 62, 44), (72, 8, 112, 48), (122, 12, 162, 52), (172, 16, 212, 56)]


def autokalibreringsinstans(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> object:
    """En korning utan kamera och nat, redo att prova autokalibreringen."""
    monkeypatch.setattr(pipeline.NightlyRunner, "__init__", lambda self, cfg, **kw: None)
    instans = pipeline.NightlyRunner(None)
    instans.cfg = SimpleNamespace(
        run=RunConfig(auto_calibrate=True, min_agreement=1, min_confidence=0.3),
        reader=ReaderConfig(),
        calibration_file=tmp_path / "calibration.json",
    )
    instans.calibration = Calibration(
        roi=(0, 0, 300, 100), digit_count=4, cell_boxes=list(GAMLA_RUTOR)
    )
    instans.similarity_threshold = 8.0
    return instans


def gruppbilder() -> list[tuple[np.ndarray, int, bytes | None]]:
    """Tre sidor fran en korning: spolttiden, vardet och flodet."""
    sidor = ((1, 5), (2, 10), (3, 4))
    bilder = []
    for markering, vikt in sidor:
        bild = np.zeros((100, 300, 3), dtype=np.uint8)
        bild[0, 0, 0] = markering
        bilder.append((bild, vikt, b"jpeg"))
    return bilder


def fejkad_bildlasning(markering: int, *, nytt_rutnat: bool) -> Reading:
    """Lases som en riktig korning: ratt sida bara med det nya rutnatet."""
    sidor = {
        1: ("0200", list("0200")),
        2: ("020", [" ", "0", "2", "0"]),
        3: ("000", [" ", "0", "0", "0"]),
    }
    value, tecken = sidor[markering]
    return Reading(
        value=value,
        confidence=0.75 if nytt_rutnat else 0.0,
        digits=[cell(tecken) for tecken in tecken],
        timestamp=0.0,
        boxes=[],
    )


def test_autokalibrering_sparar_nytt_rutnat_nar_det_laser(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    instans = autokalibreringsinstans(monkeypatch, tmp_path)
    monkeypatch.setattr(pipeline, "measure_cells", lambda *a, **kw: (list(NYA_RUTOR), ["matt"]))
    monkeypatch.setattr(
        pipeline,
        "read_image",
        lambda bild, cal, cfg, timestamp=0.0: fejkad_bildlasning(
            int(bild[0, 0, 0]), nytt_rutnat=tuple(cal.cell_boxes[0]) == tuple(NYA_RUTOR[0])
        ),
    )

    svar = instans._autokalibrera(gruppbilder())

    assert svar is not None, "det nya rutnatet ger ett varde och ska sparas"
    readings, notis = svar
    assert "flyttades" in notis
    assert instans.calibration.cell_boxes == NYA_RUTOR, "korningen ska lasa med det nya rutnatet"

    sparad = json.loads((tmp_path / "calibration.json").read_text(encoding="utf-8"))
    assert [tuple(box) for box in sparad["cell_boxes"]] == NYA_RUTOR
    assert "autokalibrerad" in sparad["notes"]
    assert {reading.value for reading in readings} == {"0200", "020", "000"}


def test_autokalibrering_sparar_inte_ett_rutnat_som_inte_laser(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Ger det nya rutnatet inget varde ar det battre att behalla det gamla."""
    instans = autokalibreringsinstans(monkeypatch, tmp_path)
    monkeypatch.setattr(pipeline, "measure_cells", lambda *a, **kw: (list(NYA_RUTOR), ["matt"]))
    monkeypatch.setattr(
        pipeline,
        "read_image",
        lambda bild, cal, cfg, timestamp=0.0: fejkad_bildlasning(
            int(bild[0, 0, 0]), nytt_rutnat=False
        ),
    )

    assert instans._autokalibrera(gruppbilder()) is None
    assert instans.calibration.cell_boxes == GAMLA_RUTOR
    assert not (tmp_path / "calibration.json").exists()


def test_autokalibrering_hoppar_over_en_liten_drift(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Nagra pixlars skillnad ar matbrus - det gamla rutnatet lases kvar."""
    instans = autokalibreringsinstans(monkeypatch, tmp_path)
    nastan_lika = [(x + 1, y, z + 1, w) for x, y, z, w in GAMLA_RUTOR]
    monkeypatch.setattr(pipeline, "measure_cells", lambda *a, **kw: (nastan_lika, ["matt"]))

    def ska_inte_lasas(*args: object, **kwargs: object) -> None:
        raise AssertionError("en liten drift ska inte leda till en ny lasning")

    monkeypatch.setattr(pipeline, "read_image", ska_inte_lasas)

    assert instans._autokalibrera(gruppbilder()) is None
    assert instans.calibration.cell_boxes == GAMLA_RUTOR
    assert not (tmp_path / "calibration.json").exists()


def test_autokalibrering_vagrar_ett_rutnat_utanfor_utsnittet(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    instans = autokalibreringsinstans(monkeypatch, tmp_path)
    utanfor = [(x, y, z, w + 200) for x, y, z, w in NYA_RUTOR]
    monkeypatch.setattr(pipeline, "measure_cells", lambda *a, **kw: (utanfor, ["matt"]))

    def ska_inte_lasas(*args: object, **kwargs: object) -> None:
        raise AssertionError("ett rutnat utanfor utsnittet ska forkastas direkt")

    monkeypatch.setattr(pipeline, "read_image", ska_inte_lasas)

    assert instans._autokalibrera(gruppbilder()) is None
    assert not (tmp_path / "calibration.json").exists()


def _redo_for_korning(instans: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> object:
    """Gor en testinstans redo att kora run_once utan kamera och nat."""
    instans.use_lamp = False
    instans.use_camera_profile = False
    instans.camera = SimpleNamespace(close=lambda: None)
    instans.ha = SimpleNamespace(configured=False)
    instans.mqtt = SimpleNamespace(
        unit="",
        disconnect=lambda: None,
        publish_result=lambda *a, **kw: None,
        publish_failure=lambda *a, **kw: None,
    )
    instans.rest = SimpleNamespace(disconnect=lambda: None)
    instans.cfg = SimpleNamespace(
        run=RunConfig(auto_calibrate=True, min_agreement=1, min_confidence=0.3, read_flow=False),
        reader=ReaderConfig(),
        mqtt=SimpleNamespace(unit=""),
        ha=SimpleNamespace(configured=False),
        calibration_file=tmp_path / "calibration.json",
    )
    monkeypatch.setattr(pipeline.NightlyRunner, "_open_publishers", lambda self: (False, False))
    monkeypatch.setattr(pipeline.NightlyRunner, "_restore_camera", lambda self, xml: None)
    monkeypatch.setattr(pipeline.NightlyRunner, "_stada_bilder", lambda self, **kw: None)
    monkeypatch.setattr(pipeline, "write_status", lambda *a, **kw: None)
    monkeypatch.setattr(pipeline.history, "append", lambda *a, **kw: None)
    return instans


def test_korningen_autokalibrerar_bara_nar_vardet_saknas(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """En lyckad korning ska aldrig rora rutnatet."""
    instans = _redo_for_korning(autokalibreringsinstans(monkeypatch, tmp_path), tmp_path, monkeypatch)

    kallad = {"ja": False}

    def autokalibrera(self: object, bilder: object) -> None:
        kallad["ja"] = True
        return None

    monkeypatch.setattr(pipeline.NightlyRunner, "_autokalibrera", autokalibrera)

    lyckad = [spoltid(bilder=3), varde("020", 0.7, bilder=10)]
    monkeypatch.setattr(
        pipeline.NightlyRunner, "_capture_and_read", lambda self, **kw: (lyckad, [], [], [])
    )
    summary = instans.run_once(save=False)

    assert summary.value == "020"
    assert kallad["ja"] is False, "en lyckad korning ska inte kalibrera om"


def test_korningen_anvander_det_autokalibrerade_vardet(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Nar rutnatet mottes om ska vardet fran samma bildserie publiceras."""
    instans = _redo_for_korning(autokalibreringsinstans(monkeypatch, tmp_path), tmp_path, monkeypatch)

    misslyckad = [varde("090", 0.05, bilder=5)]
    monkeypatch.setattr(
        pipeline.NightlyRunner,
        "_capture_and_read",
        lambda self, **kw: (misslyckad, [], [], [(np.zeros((10, 10, 3), np.uint8), 5, None)]),
    )
    monkeypatch.setattr(
        pipeline.NightlyRunner,
        "_autokalibrera",
        lambda self, bilder: (
            [spoltid(bilder=3), varde("020", 0.72, bilder=10)],
            "rutnatet flyttades 8 px",
        ),
    )

    summary = instans.run_once(save=False)

    assert summary.value == "020"
    assert summary.confidence == pytest.approx(0.72)
    assert summary.calibration_note == "rutnatet flyttades 8 px"


def test_korningen_ser_att_en_spolning_pagar(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Displayens spolningssida ska goras om till "spolning pagar", inte till ett fel."""
    instans = _redo_for_korning(autokalibreringsinstans(monkeypatch, tmp_path), tmp_path, monkeypatch)
    kallad = {"ja": False}

    def autokalibrera(self: object, bilder: object) -> None:
        kallad["ja"] = True
        return None

    monkeypatch.setattr(pipeline.NightlyRunner, "_autokalibrera", autokalibrera)

    sida = spolningssida()
    sida.weight = 5
    svep = [annan_tidssida("1144", bilder=8), sida]
    monkeypatch.setattr(
        pipeline.NightlyRunner, "_capture_and_read", lambda self, **kw: (svep, [], [], [])
    )

    summary = instans.run_once(save=False)

    assert summary.spolning is True
    assert summary.value is None
    assert "spolning" in summary.error.lower()
    assert kallad["ja"] is False, "under en spolning finns inget varde att kalibrera mot"


def test_korningen_bokfor_spolningen(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    instans = _redo_for_korning(autokalibreringsinstans(monkeypatch, tmp_path), tmp_path, monkeypatch)
    fil = tmp_path / "spolningar.jsonl"
    instans.cfg = SimpleNamespace(**{**vars(instans.cfg), "flushes_file": fil})

    sida = spolningssida()
    sida.weight = 5
    svep = [annan_tidssida("1144", bilder=8), sida]
    monkeypatch.setattr(
        pipeline.NightlyRunner, "_capture_and_read", lambda self, **kw: (svep, [], [], [])
    )

    summary = instans.run_once(save=False)

    rader = spolningar.read(path=fil)
    assert len(rader) == 1
    assert rader[0]["kalla"] == "sida"
    assert summary.spolningar["spolningar_totalt"] == 1


def test_spolningsbilden_sparas(tmp_path: Path) -> None:
    """Bilden av spolningssidan ska sparas, sa att spolningen gar att se."""
    instans = pipeline.NightlyRunner.__new__(pipeline.NightlyRunner)
    sida = spolningssida()
    sida.weight = 6

    path = instans._skriv_spolningsbild(tmp_path, [(sida, b"jpeg-data")])

    assert path is not None
    assert Path(path).name.startswith("spolning_")
    assert Path(path).read_bytes() == b"jpeg-data"


def test_ingen_spolningsbild_utan_spolning(tmp_path: Path) -> None:
    instans = pipeline.NightlyRunner.__new__(pipeline.NightlyRunner)
    vanlig = varde("024", 0.8, bilder=5)

    assert instans._skriv_spolningsbild(tmp_path, [(vanlig, b"jpeg-data")]) is None


def test_korningen_slutar_titta_nar_spolningen_syns(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Under en spolning visas aldrig 02:00 - korningen far inte titta hela fonstret.

    Matt 2026-12-23: en korning som startade 13:25 medan pumpen spolade tittade
    i 30 minuter (WINDOW_S=1800) utan att nagonsin se spolttiden, och under
    tiden blockerades alla andra lasningar.
    """
    sida = spolningssida()
    klockan = Reading(value="1346", confidence=0.0, digits=[], timestamp=0.0, boxes=[], ok=False)
    bilder = iter([klockan, sida, klockan, sida, sida, sida, klockan, sida, sida] + [klockan] * 100_000)

    _, sedda = fejkad_korning(
        monkeypatch,
        tmp_path,
        FejkKamera(),
        duration_s=5.0,
        lasare=lambda *a, **kw: next(bilder),
    )

    # Sjatte strecksidan ar bild nummer 9 - dar ska korningen stanna.
    assert sedda["antal"] == 9


def test_en_enstaka_strecksida_stoppar_inte_korningen(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Nagra strecksidor racker inte - en toning far inte avbryta en vanlig lasning."""
    sida = spolningssida()
    klockan = Reading(value="1346", confidence=0.0, digits=[], timestamp=0.0, boxes=[], ok=False)
    bilder = iter([sida] * 5 + [klockan] * 100_000)

    _, sedda = fejkad_korning(
        monkeypatch,
        tmp_path,
        FejkKamera(),
        duration_s=0.3,
        lasare=lambda *a, **kw: next(bilder),
    )

    assert sedda["antal"] > 5


def test_autokalibrering_godkanner_spolningssidan(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Under en spolning finns inget varde - men strecksidan visar att rutnatet sitter.

    Matt 2026-12-23: kameran flyttade sig 15 px vid saltpafyllning mitt under en
    spolning. Med det gamla rutnatet hamnade strecket i segment e, med det nya
    lastes sidan rent som '3-44'.
    """
    instans = autokalibreringsinstans(monkeypatch, tmp_path)
    monkeypatch.setattr(pipeline, "measure_cells", lambda *a, **kw: (list(NYA_RUTOR), ["matt"]))
    klockan = Reading(value="1346", confidence=0.0, digits=[cell(t) for t in "1346"],
                      timestamp=0.0, boxes=[])
    fel = Reading(value="3-11", confidence=0.0, digits=[cell(t) for t in "3?11"],
                  timestamp=0.0, boxes=[])

    def lasning(bild: np.ndarray, cal: Calibration, cfg: object, timestamp: float = 0.0) -> Reading:
        nytt = tuple(cal.cell_boxes[0]) == tuple(NYA_RUTOR[0])
        if int(bild[0, 0, 0]) == 2:
            return spolningssida() if nytt else fel
        return klockan

    monkeypatch.setattr(pipeline, "read_image", lasning)

    svar = instans._autokalibrera(gruppbilder())

    assert svar is not None, "strecksidan med det nya rutnatet ar bevis nog"
    assert instans.calibration.cell_boxes == NYA_RUTOR
    assert (tmp_path / "calibration.json").exists()


def test_korningen_slutar_utan_spolttid(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Syns inte 02:00 pa tre minuter ska korningen sluta - inte titta i 30."""
    monkeypatch.setattr(pipeline, "UTAN_SPOLTTID_S", 0.05)

    import time as tid

    borjade = tid.perf_counter()
    fejkad_korning(monkeypatch, tmp_path, FejkKamera(), duration_s=5.0)

    # Utan gransen hade den tittat hela fonstret (fem sekunder).
    assert tid.perf_counter() - borjade < 2.0
