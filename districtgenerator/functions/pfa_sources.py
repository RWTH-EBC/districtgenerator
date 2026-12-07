"""Prepare the heat carrier and source temperatures for each PfA potential."""

import argparse
from collections import namedtuple
import math
import re
from pathlib import Path

import pandas as pd

from . import pfa_climate
from .pfa_industries import HEAT
from .pfa_sites import PFA_SHEET, assign_pfa_sites
from .waste_heat_paths import DEFAULT_DWD_GRID


NAME = "Name des Abw\xe4rmepotentials"
DESCRIPTION = "Erg\xe4nzende Informationen zum Abw\xe4rmepotential"
NOTES = "Weitere Hinweise"
SOURCE_KEY = ["Unternehmens_ID", "Melde_ID", "Original_Excel_Zeile"]
MEDIUM = "Waermetraeger_Klasse"
EVIDENCE = "Waermetraeger_Beleg"
STATUS = "Waermetraeger_Status"
MODEL_MEDIUM = "Waermetraeger_Modell"
MODEL_MEDIUM_STATUS = "Waermetraeger_Modell_Status"
MODEL_MEDIUM_EVIDENCE = "Waermetraeger_Modell_Beleg"
MEDIUM_NO_CUE = "KEIN_MEDIUM_ERKANNT"
MEDIUM_PROCESS_UNCLEAR = "PROZESSSTROM_MEDIUM_UNGEKLAERT"
MODEL_MEDIUM_REFRIGERATION = "MODELLANNAHME_KAELTEANLAGE_WASSER"
MODEL_MEDIUM_COMPRESSED_AIR = "MODELLANNAHME_DRUCKLUFT_WASSER"
MODEL_MEDIUM_CHP = "MODELLANNAHME_BHKW_WASSER"
MODEL_MEDIUM_BOILER = "MODELLANNAHME_KESSEL_RAUCHGAS"
MODEL_MEDIUM_HEAT_REJECTION = "MODELLANNAHME_RUECKKUEHLUNG_WASSER"
MODEL_MEDIUM_COOLING = "MODELLANNAHME_KUEHLWASSER"
MODEL_MEDIUM_DRYING = "MODELLANNAHME_TROCKNERABLUFT"
MODEL_MEDIUM_FURNACE = "MODELLANNAHME_OFEN_RAUCHGAS"
MEDIUM_FROM_FREE_TEXT = "FREITEXT_ERGAENZUNG"
MODEL_MEDIUM_FROM_FREE_TEXT = "MODELLANNAHME_FREITEXT"
PFA_TEMPERATURE = "Durchschnittliches Temperaturniveau (in \xb0C)"
PFA_POWER = "Maximale thermische Leistung (in kW)"
INLET_TEMPERATURE = "Quelle_T_ein_C"
TEMPERATURE_STATUS = "Quelle_T_ein_Status"
TEMPERATURE_EVIDENCE = "Quelle_T_ein_Beleg"
INLET_LOW = "Quelle_T_ein_niedrig_C"
INLET_HIGH = "Quelle_T_ein_hoch_C"
REFERENCE_TEMPERATURE = "Quelle_T_ref_C"
REFERENCE_STATUS = "Quelle_T_ref_Status"
REFERENCE_EVIDENCE = "Quelle_T_ref_Beleg"
REFERENCE_OFFSET = "Quelle_T_ref_Differenz_K"
REPORTED_WATER_FLOW = "Quelle_Abwasser_Volumenstrom_m3_h"
MODEL_REFERENCE = "Quelle_T_ref_Modell_C"
MODEL_INLET = "Quelle_T_ein_Temperaturpaar_C"
MODEL_REFERENCE_STATUS = "Quelle_T_ref_Modell_Status"
MODEL_REFERENCE_SCENARIO = "Quelle_T_ref_Modell_Szenario"
MODEL_REFERENCE_EVIDENCE = "Quelle_T_ref_Modell_Beleg"

PFA_MEAN = "PFA_MITTELTEMPERATUR"
MEASURED = "MESSWERT_AUSKOPPLUNG"
MISSING_TEMPERATURE = "TEMPERATUR_FEHLT"
IMPLAUSIBLE_TEMPERATURE = "TEMPERATUR_UNPLAUSIBEL"
REFERENCE_REPORTED = "PFA_T_REF_ANGEGEBEN"
REFERENCE_DERIVED = "PFA_T_REF_AUS_DIFFERENZ"
REFERENCE_FLOW = "PFA_T_REF_AUS_WASSERSTROM"
DIRECT_FLOW = "PFA_WASSERSTROM_DIREKT"
REFERENCE_AMBIENT = "PFA_T_REF_UMGEBUNG_OHNE_WERT"
REFERENCE_MISSING = "PFA_T_REF_FEHLT"
REFERENCE_AMBIGUOUS = "PFA_T_REF_MEHRDEUTIG"
REFERENCE_IMPLAUSIBLE = "PFA_T_REF_UNPLAUSIBEL"
REFERENCE_ANCHOR_MISSING = "PFA_T_REF_ABZUG_OHNE_WARME_TEMPERATUR"
REFERENCE_SITE_ANNUAL = "T_REF_DWD_STANDORT_JAHRESMITTEL"
REFERENCE_NO_SITE_ANNUAL = "T_REF_DWD_STANDORT_FEHLT"
REFERENCE_NO_CARRIER = "T_REF_WAERMETRAEGER_UNGEKLAERT_ODER_DIFFUS"
REFERENCE_NO_WARM = "T_REF_WARME_TEMPERATUR_FEHLT"
REFERENCE_NOT_BELOW_WARM = "T_REF_SZ_UNTER_WARM_NICHT_ERFUELLT"
# Screening limits only; they do not certify a feasible temperature for a medium.
MIN_TEMPERATURE_C = -273.15
MAX_TEMPERATURE_C = 2000.0

WATER, AIR, GAS, STEAM = "WASSER", "LUFT", "RAUCH_PROZESSGAS", "WASSERDAMPF"
GLYCOL, OIL, REFRIGERANT = "GLYKOLGEMISCH", "THERMOOEL", "KAELTEMITTEL"
DIFFUSE, UNKNOWN = "DIFFUS", "UNGEKLAERT"
MODELED_MEDIA = (WATER, AIR, GAS, STEAM, GLYCOL, OIL, REFRIGERANT)

_MEDIA = {
    GLYCOL: r"\b(?:wasser[ -]*glykol|glykol|glycol|propylenglykol|ethylenglykol)\w*",
    OIL: r"\b(?:thermooel|waermetraegeroel|waermeoel|thermaloel|thermal oil|heissoel|oelkuehlung|kuehloel)\w*",
    REFRIGERANT: r"\b(?:kaeltemittel(?:strom|kreislauf|dampf)?|heissgasenthitzung)\b",
    STEAM: r"\b(?:prozessdampf|wasserdampf|(?:turbinen)?abdampf|brueden|sattdampf|entspannungsdampf|nassdampf|heizdampf|restdampf)\w*|\bdampf\b",
    GAS: r"\b(?:rauchgas|(?:kessel|verbrennungs|brenner|feuerungs|motor|ofen|rest)abgas|restrauchgas|prozessgas|abgas)\w*",
    WATER: r"\b(?:(?:motor|rueck)?kuehlwasser|abwasser|warmwasser|heisswasser|heizwasser|prozesswasser|"
           r"wasserkuehlkreislauf|kaltwasser(?:strom|kreislauf)|wasserstrom|kondensat(?!ion))\w*",
    AIR: r"\b(?:(?:hallen|prozess|trockner|ofen)?abluft|fortluft|kuehlluft|luftstrom|warmluft|heissluft)\w*|"
         r"\b(?:warme\s+druckluft|druckluftstrom)\b",
    DIFFUSE: r"\b(?:diffus\w*\s+(?:abwaerme|waerme)|strahlungswaerme|waermestrahlung|ofenoberflaeche|oberflaechenstrahlung)\w*",
}
_MEDIA = {medium: re.compile(pattern) for medium, pattern in _MEDIA.items()}
_DECLARED = re.compile(
    r"\b(?:abwaermetraeger|waermetraeger|traegermedium|abwaermefuehrendes\s+medium)\s*"
    r"(?::|=|ist\b|sind\b|besteht\s+aus\b)\s*([^.;\n|]{1,90})"
)
_MIXTURE = re.compile(r"\b(?:kuehlwasser|wasser|sole)[ /-]*(?:mit\s+)?(?:\d+[.,]?\d*\s*%\s*)?glykol\w*")
_PLAIN_MEDIA = {WATER: re.compile(r"\bwasser\b"), AIR: re.compile(r"\b(?:luft|druckluft)\b")}
_UMLAUTS = str.maketrans({"\xe4": "ae", "\xf6": "oe", "\xfc": "ue"})
_NON_AIR_PROCESS = re.compile(
    r"\bprozess(?:strom)?\s*[-\u2013]?\s*und\s+nicht\s+(?:(?:den|der)\s+)?luftstrom\b|"
    r"\b(?:bezieht|beziehen)\s+sich\s+nicht\s+auf\s+(?:den|der)\s+luftstrom\b"
)
_REPORTED_AIR = re.compile(r"\b(?:waerme|abwaerme)poten[tz]ial\s+der\s+luft\b")
_DUCTED_AIR = re.compile(
    r"\b(?:diffus\w*\s+)?abwaerme\b[^.;|\n]{0,85}\bwird\s+ueber\s+(?:\d+\s+)?ventilatoren\s+"
    r"in\s+(?:\d+\s+)?kanaele[n]?\s+nach\s+aussen\s+transportiert\b"
)
_REPORTED_TOWER_WATER = re.compile(
    r"\bwaerme\s+wird\s+von\s+(?:aufbereitetem\s+)?(?:kanal|kuehl|fluss|see)wasser\s+"
    r"im\s+kondensator\s+aufgenommen\s+und\s+in\s+[^.;|\n]{0,55}"
    r"\bnasskuehltu(?:rm|erm)\w*\s+an\s+die\s+umgebung\s+abgegeben\b"
)
_CHP = re.compile(r"\b(?:bhkw|blockheizkraftwerk|gasmotor)\w*")
_CHP_EXHAUST_TITLE = re.compile(r"\b(?:kamin|schornstein)\b")
_CHP_EXHAUST_DETAIL = re.compile(
    r"\b(?:rest(?:rauchgas|abgas)|motorabgas)\w*|"
    r"\babwaerme\s+(?:(?:am|vom|aus\s+dem)\s+)?schornstein\b|"
    r"\babwaerme,?\s+die\s+den\s+schornstein\b|"
    r"\bder\s+verbleibende\s+teil\s+wird\s+ueber\s+den\s+kamin\s+abgefuehrt\b|"
    r"\bwaerme\s+steht\b[^.;|\n]{0,95}\bvor\s+der\s+einleitung\s+in\s+den\s+schornstein\b"
)
_CHP_MOTOR_WATER = re.compile(r"\b(?:motorkuehlwasser|motorwasserwaerme)\w*")
_CHP_REPORTED_WATER = re.compile(
    r"\b(?:gemeldete|angegebene|bilanzierte)\s+(?:abwaerme|waerme)\s+"
    r"(?:liegt|steht|wird)\s+(?:bereits\s+)?(?:gemeinsam\s+)?"
    r"(?:im|in\s+(?:einem|dem))\s+(?:gemeinsamen\s+)?(?:heiz|warm|heiss)wasserkreis\w*"
    r"\s+(?:vor\b|zur\s+verfuegung\b|bereitgestellt\b|abgegeben\b|ausgekoppelt\b)"
)
_CHP_MIXED_HEAT = re.compile(
    r"\b(?:abwaermepoten[tz]ial|gemeldete\s+abwaerme)\s+umfasst\s+sowohl\b[^.;|\n]{0,180}\bals\s+auch\b"
)
_GENERIC_COOLING = re.compile(r"\b(?:kuehlanlage|kuehler|klimaanlage|kaelte\s*\d|kompressor)\w*")
_DRYING = re.compile(r"\b(?:trockner|trocknung|spruehtrock|trockenkammer|spruehturm)\w*")
_REFRIGERATION = re.compile(
    r"\b(?:gewerbekaelte|kaelte(?:anlage|erzeugung|maschine|verbund)|verfluessiger|"
    r"kaeltekompressor|kaelteverdichter)\w*"
)
_COMPRESSED_AIR = re.compile(r"\b(?:druckluft|luftkompressor|luftverdichter)\w*")
_COMPETING_HEAT_CUE = re.compile(
    r"\b(?:feste[nr]?\s+abwaerme|abwaerme\s+aus\s+feststoffen|produktgebundene[nr]?\s+abwaerme|"
    r"produktabwaerme\s+(?:von\s+)?(?:gesenkschmiede|schmiede|werkstueck)\w*|oberflaechenwaerme)\b|"
    r"\b(?:verbrennungsgas|ofengas|abgase|kaminrauch|feuerungsabgas)\w*"
)
_BOILER = re.compile(r"\b(?:dampfkessel|dampferzeuger|heizkessel|gaskessel|heisswasserkessel|kessel)\w*")
_BOILER_COUNTER_CUE = re.compile(
    r"\b(?:elektro(?:dampf|heiz|heisswasser)?(?:kessel|erzeuger)|elektroden(?:kessel|dampferzeuger)|"
    r"elektrisch(?:e[rsnm]?)?\s+(?:beheizt|betrieben|dampferzeug)|"
    r"(?:absalz|abschlaemm)\w*|dampfstrom)\w*"
)
_HEAT_REJECTION = re.compile(r"\b(?:(?:nass|trocken)?kuehltu(?:rm|erm)|rueckkuehl)\w*")
_FURNACE = re.compile(r"\b(?:ofen|schmelzofen|kammerofen|brennofen|gluehofen|drehrohrofen)\w*")
_FURNACE_EXHAUST = re.compile(
    r"\b(?:ofen(?:abgas|rauchgas)|feuerungsabgas|verbrennungsgas|restabgas|restrauchgas)\w*|"
    r"\babwaerme\s+(?:aus\s+dem|vom|am)\s+(?:kamin|schornstein)\b"
)
_FURNACE_COUNTER_CUE = re.compile(
    r"\b(?:elektro(?:lichtbogen|ofen|schmelzofen)|lichtbogenofen|induktions(?:schmelz)?ofen|"
    r"elektrisch(?:e[rsn]?)?\s+(?:beheizt|betrieben)|produkt(?:ab)?waerme|oberflaechenwaerme|"
    r"(?:ofen|anlagen)oberflaeche|waermeabstrahlung|(?:ofen|gehaeuse)kuehlung|"
    r"waerme\s+(?:der|aus\s+den|von(?:\s+den)?)\s+(?:heissen?\s+)?(?:werkstueck|produkt))\w*"
)
_DATA_CENTER = re.compile(r"\b(?:rechenzentrum|server|datacenter|data\s*center)\w*")

_REF_LABEL = (
    r"\b(?:(?P<upper>obere[nrms]?\s+)|untere[nrms]?\s+)?"
    r"(?:bezugstemperatur|referenztemperatur|bezugstemp\.)(?!\w)"
)
_REF_LINK = r"\s*(?:(?:[:=]|(?:von|ist|sind|betr\xe4gt|wurde[n]?)\b)\s*)?"
_NOT_RANGE = r"(?!\s*(?:bis\b|(?:[-/\u2013\u2014]|und\b|oder\b)\s*[+-]?\d))"
_NUMBER_DEGREES = r"(?P<value>[+\-\u2212]?\d+(?:[.,]\d+)?)\s*\xc2?\s*\xb0"
_DEGREES = _NUMBER_DEGREES + r"\s*C\b" + _NOT_RANGE
_HEAT_BASIS = r"\b(?:w\xe4rmemenge|w\xe4rmeleistung|abwaermepotenzial|abw\xe4rmepoten[tz]ial)"
_COOLING_BASIS = r"(?:abk\xfchlung|(?:abgas)?ausk\xfchlung)\s+auf"
_AMBIENT = r"umgebungstemp(?:eratur\b|\.)"
_HEAT_COOLING = _HEAT_BASIS + r"\w*\s+(?:ist\s+)?bezogen\s+auf\s+" + _COOLING_BASIS
_DIRECT_REFERENCE = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    _REF_LABEL + _REF_LINK + _DEGREES,
    _REF_LABEL + _REF_LINK
    + r"jahresdurchschnittstemperatur(?:\s+[^\W\d_]+){0,3}\s+" + _DEGREES,
    r"\bberechnet\s+(?:gegen|mit)\s+" + _DEGREES + r"\s+" + _REF_LABEL,
    _HEAT_COOLING + r"\s+" + _DEGREES,
    rf"(?:{_REF_LABEL}{_REF_LINK}|{_HEAT_COOLING}\s+)(?:die\s+|der\s+)?"
    + _AMBIENT + _REF_LINK + _DEGREES,
    r"\b" + _COOLING_BASIS + r"\s+" + _NUMBER_DEGREES + r"(?:\s*C\b)?"
    + r"\s+(?:ca\.\s+|(?:bei\s+(?:[^.;\n]|\.(?=\d)){0,40})?\bergibt\s+)\d+(?:[.,]\d+)?\s*kW",
    r"\b" + _COOLING_BASIS + r"\s+" + _DEGREES
    + r"\)\s+wurde\s+bilanziert\b",
    r"\b(?:nur\s+)?w\xe4rmeenergie\s+oberhalb\s+von\s+" + _DEGREES + r"\s+ber\xfccksichtigt\b",
))
_DELTA_REFERENCE = re.compile(
    _REF_LABEL + _REF_LINK
    + r"ausgangstemp(?:eratur\b|\.)\s*(?:abzgl\.|abzueglich\b|abz\xfcglich\b|minus\b|[-\u2212])\s*"
    + r"(?P<value>\d+(?:[.,]\d+)?)\s*K\b" + _NOT_RANGE,
    re.IGNORECASE,
)
_AMBIENT_REFERENCE = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    _REF_LABEL + _REF_LINK + r"(?:der\s+|die\s+)?" + _AMBIENT,
    _REF_LABEL + _REF_LINK + r"ausgangstemp(?:eratur\b|\.)\s+unbekannt\s*,\s*daher\s+" + _AMBIENT,
    r"\b(?:w\xe4rmeinhalt|energieinhalt)\b[^.;:\n]{0,120}gegen\xfcber\s+(?:der\s+)?" + _AMBIENT,
    r"\babgasausk\xfchlung\s+auf\s+(?:die\s+)?" + _AMBIENT,
    _HEAT_COOLING + r"\s+(?:die\s+)?" + _AMBIENT,
))

_WATER_OPERATING_PAIR = re.compile(
    r"\b(?:temperaturen\s+im\s+mittel\s+(?P<cold>[\d.,]+)\s+im\s+vorlauf\s+und\s+"
    r"(?P<hot>[\d.,]+)\s*\xb0\s*C\s+im\s+r\xfccklauf|"
    r"VL\s+(?P<vl>[\d.,]+)\s*\xb0\s*C\s*/\s*RL\s+(?:ca\.\s*)?(?P<rl>[\d.,]+)\s*\xb0\s*C|"
    r"T\s*ein\s*=\s*(?P<inlet>[\d.,]+)\s*\xb0\s*C\s+T\s*aus\s*=\s*(?P<outlet>[\d.,]+)\s*\xb0\s*C)"
    r"(?=\s*(?:[,;.]|bei\b|V\s*=|$))",
    re.IGNORECASE,
)
_WATER_DELTA = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    r"\bTemperaturdifferenz zwischen Vorlage und R\xfccklaufbecken betr\xe4gt\s+(?P<value>[\d.,]+)\s*(?:K\b|\xb0\s*C\b)",
    r"\bDaten:\s*Durchschnitt\s+[\d.,]+\s*m[\xb33]/h,\s*dT\s*=\s*(?P<value>[\d.,]+)\s*K\b",
    r"\bbei einem Delta\s*t\s+von\s+(?P<value>[\d.,]+)\s*(?:K\b|\xb0\s*C\b)"
    r"\s+und\s+[\d.,]+\s*m[\xb33]/h\s+ergibt\s+sich\s+eine\s+theoretische\s+Leistung",
    r"\btemperaturunterschied\s+(?P<value>[\d.,]+)\s*\xb0\s*C\s*=\s*[\d.,]+\s*kWh",
    r"\btemperatur\s+von\s+ca\.\s*[\d.,]+\s*\xb0\s*C\s*/\s*ca\.\s*[\d.,]+\s*m[\xb33]/a"
    r"\s+mit\s+einer\s+nutzung\s+von\s+(?P<value>[\d.,]+)\s*\xb0?\s*C\b",
))
_GAS_OR_AIR_PAIR = re.compile(
    r"\b(?:abgastemp(?:eratur)?|ablufttemperatur)\s*[:=]?\s*(?P<hot>[\d.,]+)\s*\xb0\s*C?"
    r"\s*->\s*(?P<cold>[\d.,]+)\s*\xb0\s*C?", re.IGNORECASE,
)
_HOT_OPERATING_POINT = r"(?P<hot>[+-]?\d+(?:[.,]\d+)?)\s*\xb0\s*C\b"
_EXPLICIT_PROCESS_BASIS = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    r"\bberechnet\s+ist\s+die\s+leistung\s+bei\s+einer\s+abk\xfchlung\s+der\s+abluft\s+auf\s+" + _DEGREES,
    r"\benergiemengen/leistungen\s+ergeben\s+sich\s+aus\s+theoretischer\s+abk\xfchlung\s+der\s+abluft\s+von\s+"
    + _HOT_OPERATING_POINT + r"\s+auf\s+" + _DEGREES,
    r"\bmaximale\s+thermische\s+leistung\s+[\d.,]+\s*kW\s+bei\s+[\d.,]+\s*K\s+abk\xfchlung\s*"
    r"\(annahme\s+" + _HOT_OPERATING_POINT + r"\s+auf\s+" + _DEGREES + r"\)",
    r"\bleistung\s+ist\s+bei\s+entnahme\s+der\s+w\xe4rme\s+bis\s+auf\s+ein\s+niveau\s+von\s+" + _DEGREES
    + r"\s+abgesch\xe4tzt\b",
    r"\b(?:gesch\xe4tzte|abgesch\xe4tzte)\s+leistung\s+ergibt\s+sich\s+aus\s+der\s+abk\xfchlung\s+des\s+"
    r"abgasstroms\s+auf\s+(?:ca\.\s*)?" + _DEGREES + r"\s*\(taupunkt\)",
))
_WASTEWATER_FLOW = re.compile(
    r"\babwasserstrom\s*\(\s*(?:ca\.\s*)?(?P<flow>\d+(?:,\d+)?)\s*m[\xb33]\s*/\s*h\s*\)", re.IGNORECASE,
)
_WATER_FLOW = re.compile(
    r"\br\xfccklauftemperatur\s+von\s+(?P<hot>[\d.,]+)\s*\xb0\s*C\s+und\s+einen\s+"
    r"volumenstrom\s+von\s+(?P<flow>\d+(?:\.\d{3})*(?:,\d+)?)\s*m[\xb33]/h\.\s*"
    r"(?:mit\s+|die\s+anlage\s+l\xe4uft\s+(?:konstant\s+)?)(?P<hours>\d+(?:\.\d{3})*(?:,\d+)?)\s+"
    r"(?:betriebs)?stunden\s+pro\s+jahr\b", re.IGNORECASE,
)
# Volumetric heat capacity for liquid water near the operating points, in kWh/(m3 K).
WATER_VOLUMETRIC_HEAT_CAPACITY = 1.16


def _normalize(text):
    return "" if pd.isna(text) else str(text).casefold().translate(_UMLAUTS)


def _mentions(text, *, explicit=False):
    matches = {}
    if mixture := _MIXTURE.search(text):
        matches[GLYCOL] = mixture.group()
        text = _MIXTURE.sub(" ", text)
    matches.update({medium: match.group() for medium, pattern in _MEDIA.items() if (match := pattern.search(text))})
    if explicit:
        for medium, pattern in _PLAIN_MEDIA.items():
            if medium not in matches and (match := pattern.search(text)):
                matches[medium] = match.group()
    return matches


def _classify_potential(name, description, notes):
    name, description, notes = map(_normalize, (name, description, notes))
    detail_text = " | ".join((description, notes))
    full_text = " | ".join((name, detail_text))
    declared = _mentions(" | ".join(_DECLARED.findall(full_text)), explicit=True)
    title = _mentions(name, explicit=name.strip() in {"wasser", "luft"})
    detail = _mentions(detail_text)

    # A stated carrier wins over a device name. Contradictory clues are never merged into one potential.
    if declared:
        matches, origin = declared, "MEDIUM_ANGEGEBEN"
    else:
        non_air = _NON_AIR_PROCESS.search(detail_text)
        if non_air:
            title.pop(AIR, None)
            detail.pop(AIR, None)
            if not title and not detail:
                return UNKNOWN, MEDIUM_PROCESS_UNCLEAR, non_air.group()
        elif air := _REPORTED_AIR.search(detail_text) or _DUCTED_AIR.search(detail_text):
            if set(title | detail).issubset({AIR, DIFFUSE}):
                return AIR, "FREITEXT_HINWEIS", f"{AIR}: {air.group()}"
        if tower_water := _REPORTED_TOWER_WATER.search(detail_text):
            if set(title | detail).issubset({WATER, STEAM, AIR}):
                return WATER, "FREITEXT_HINWEIS", f"{WATER}: {tower_water.group()}"
        if _CHP.search(name):
            if reported_water := _CHP_REPORTED_WATER.search(detail_text):
                return WATER, "FREITEXT_HINWEIS", f"{WATER}: {reported_water.group()}"
            if mixed := _CHP_MIXED_HEAT.search(detail_text):
                return UNKNOWN, "MEHRERE_MEDIEN", mixed.group()
            if not title and not detail:
                if gas := _CHP_EXHAUST_TITLE.search(name):
                    title[GAS] = gas.group()
                if gas := _CHP_EXHAUST_DETAIL.search(detail_text):
                    detail[GAS] = gas.group()
                if water := _CHP_MOTOR_WATER.search(full_text):
                    detail[WATER] = water.group()
        if not title and not detail and _FURNACE.search(name):
            if gas := _FURNACE_EXHAUST.search(full_text):
                detail[GAS] = gas.group()
        if title:
            matches, origin = {**detail, **title}, "POTENZIALNAME"
        else:
            matches, origin = detail, "FREITEXT_HINWEIS"

    evidence = "; ".join(f"{medium}: {term}" for medium, term in matches.items())
    if len(matches) == 1:
        return next(iter(matches)), origin, evidence
    return UNKNOWN, "MEHRERE_MEDIEN" if matches else MEDIUM_NO_CUE, evidence


def _apply_model_medium_defaults(result, records):
    result[[MODEL_MEDIUM, MODEL_MEDIUM_STATUS, MODEL_MEDIUM_EVIDENCE]] = (
        result[[MEDIUM, STATUS, EVIDENCE]].to_numpy()
    )
    no_cue = result[STATUS].eq(MEDIUM_NO_CUE)
    mixed_chp = result[STATUS].eq("MEHRERE_MEDIEN") & result[EVIDENCE].str.contains(_CHP_MIXED_HEAT)
    candidates = result[MEDIUM].eq(UNKNOWN) & (no_cue | mixed_chp)
    if not candidates.any():
        return

    texts = records.loc[candidates].apply(lambda column: column.map(_normalize))
    no_cue = no_cue.loc[candidates]
    name = texts[NAME]
    full_text = name.str.cat(texts[[DESCRIPTION, NOTES]], sep=" | ")
    refrigeration = full_text.str.contains(_REFRIGERATION)
    compressed_air = full_text.str.contains(_COMPRESSED_AIR)
    specific = no_cue & (refrigeration ^ compressed_air) & ~full_text.str.contains(_COMPETING_HEAT_CUE)
    chp = name.str.contains(_CHP)
    boiler = name.str.contains(_BOILER)
    rejection = name.str.contains(_HEAT_REJECTION)
    tower_note = (texts[DESCRIPTION].str.strip().str.fullmatch(_HEAT_REJECTION)
                  | texts[NOTES].str.strip().str.fullmatch(_HEAT_REJECTION))
    cooling = name.str.contains(_GENERIC_COOLING)
    drying = name.str.contains(_DRYING)
    furnace = name.str.contains(_FURNACE)
    # Do not infer a single default when the title identifies several equipment types.
    eligible = (~specific & ~name.str.contains(_DATA_CENTER)
                & (chp.astype(int) + boiler + rejection + cooling + drying + furnace).eq(1))
    generic = eligible & no_cue & ~(refrigeration | compressed_air)
    candidate_positions = candidates.to_numpy().nonzero()[0]
    medium_col, status_col, evidence_col = (
        result.columns.get_loc(column) for column in (MODEL_MEDIUM, MODEL_MEDIUM_STATUS, MODEL_MEDIUM_EVIDENCE)
    )
    for mask, text, medium, status, rule in (
        (specific & refrigeration, full_text, WATER, MODEL_MEDIUM_REFRIGERATION, _REFRIGERATION),
        (specific & compressed_air, full_text, WATER, MODEL_MEDIUM_COMPRESSED_AIR, _COMPRESSED_AIR),
        (eligible & chp, name, WATER, MODEL_MEDIUM_CHP, _CHP),
        (eligible & no_cue & boiler & ~full_text.str.contains(_BOILER_COUNTER_CUE),
         name, GAS, MODEL_MEDIUM_BOILER, _BOILER),
        (eligible & no_cue & rejection, name, WATER, MODEL_MEDIUM_HEAT_REJECTION, _HEAT_REJECTION),
        (no_cue & tower_note & ~specific & ~name.str.contains(_DATA_CENTER)
         & ~(chp | boiler | rejection | cooling | drying | furnace),
         full_text, WATER, MODEL_MEDIUM_HEAT_REJECTION, _HEAT_REJECTION),
        (generic & cooling, name, WATER, MODEL_MEDIUM_COOLING, _GENERIC_COOLING),
        (generic & drying, name, AIR, MODEL_MEDIUM_DRYING, _DRYING),
        (generic & furnace & ~full_text.str.contains(_FURNACE_COUNTER_CUE),
         name, GAS, MODEL_MEDIUM_FURNACE, _FURNACE),
    ):
        positions = candidate_positions[mask.to_numpy()]
        result.iloc[positions, medium_col] = medium
        result.iloc[positions, status_col] = status
        result.iloc[positions, evidence_col] = text[mask].map(lambda value: rule.search(value).group()).to_numpy()


_TEXT_EVIDENCE, _TEXT_ASSUMPTION, _TEXT_OTHER, _TEXT_OPEN = "TEXTBELEG", "MODELLANNAHME", "SEPARAT", "OFFEN"
_MediumTextRule = namedtuple("_MediumTextRule", "name medium pattern")


def _medium_text_rule(name, medium, pattern):
    return _MediumTextRule(name, medium, re.compile(pattern))


# These phrases identify the reported or calculated stream, not just a device in the process.
_TEXT_STREAM = (
    _medium_text_rule("Wasser als Medium benannt", WATER,
         r"\bwasser\s+als\s+(?:waermetraeger|waermetragendes\s+medium)\b|"
         r"\bwaermetraeger(?:medium)?\s*:\s*wasser\b|"
         r"(?:^|\|)\s*wassergebunden\s*(?=\||$)"),
    _medium_text_rule("Oel als Medium benannt", OIL,
         r"\bwaermetraeger(?:medium)?\s*:\s*(?:thermo[- ]?)?oel\b"),
    _medium_text_rule("Abwasser oder Kreislaufwasser als Strom", WATER,
         r"\b(?:es handelt sich um|abwaerme (?:aus|des))\s+"
         r"(?:der\s+|dem\s+|einen?\s+)?(?:kreislaufwasser|(?:end|gereinigtes?\s+)?abwasser)\w*|"
         r"\b(?:waerme|abwaerme)\s+(?:wird|wird bereits)\s+(?:ueber|mit)\s+"
         r"(?:dem\s+|einen?\s+|das\s+)?(?:heizwasser|warmwasser|kuehlwasser)\w*|"
         r"\b(?:werden|wird)\s+mit\s+wasser\s+gekuehlt\.\s+dieses\s+wird\s+dabei\b|"
         r"\brz-abwaerme\s+wird\s+durch\s+warm-\s*&\s*kaltwasserkuehlung\b"),
    _medium_text_rule("Wasser-Glykol-Gemisch im benannten Kreis", GLYCOL,
         r"\bkaltwassersatz\s+aus\s+(?:einem\s+)?wasser[- ]glykol[- ]gemisch\b"),
    _medium_text_rule("Abluft als Berechnungsbasis", AIR,
         r"\b(?:dichte\s+(?:der\s+)?luft\s*[:=]\s*[\d,.]+\s*kg|"
         r"(?:werte|daten)\s+zum\s+leistungsprofil\s+ergeben\s+sich\s+aus\s+der\s+abwaermeluftmessung)"),
    _medium_text_rule("Gefuehrte Abluft als gemeldeter Strom", AIR,
         r"\b(?:feuchte\s+)?abwaermeluft\s+wird\s+ueber\b|"
         r"\babwaerme\s+wird\b[^.|;]{0,145}\bueber\s+einen\s+abluftkanal\b|"
         r"\bdie\s+abluft\s+von\b[^.|;]{0,100}\bwird\s+in\s+einem\s+abluftkanal\s+gebuendelt\b|"
         r"\b(?:erzeugung|bereitung)\s+von\s+\d+\s*\u00b0\s*c\s+warmwasser\s+durch\s+die\s+(?:heisse\s+)?abluft\b|"
         r"\b(?:abluft|abluftstrom)\s+wird\b[^.|;]{0,140}\b(?:an die umgebung|ins freie|nach draussen)\b|"
         r"\babwaermepoten[tz]ial\s+besteht\s+aus\s+feuchter\s+luft\b|"
         r"\bverbrauchte\s+luft\s+wird\s+kanalisiert\b|"
         r"(?:^|\|)\s*staubige\s+feuchte\s+luft\s*(?=\||$)"),
    _medium_text_rule("Abgas an der Abgabe oder als Berechnungsbasis", GAS,
         r"\b(?:die\s+)?(?:dabei\s+)?(?:entstehenden|entstehende)\s+(?:heissen?\s+)?(?:rauch|ab)gas\w*\s+"
         r"werden\s+ueber\s+(?:einen?\s+)?(?:kamin|schornstein)\b|"
         r"\b(?:abgas|rauchgas)\s+kann\s+bis\s+auf\s+[\d.,]+\s*\u00b0\s*c\s+abgekuehlt\b|"
         r"\b(?:waerme|abwaerme)\s+aus\s+(?:dem\s+)?(?:abgas|rauchgas|reingas)(?:strom|volumenstrom)?\b|"
         r"\b(?:schornstein|abgas|rauchgas)abwaerme\s+aus\s+(?:einem?\s+)?(?:gas|holz|biomasse|oel)\w*|"
         r"\bverbrennungsabgase?\s+aus\s+einer\s+gasturbine\s+werden\b|"
         r"\babgasschornstein\s+einer\s+heizung\b|"
         r"\babkuehlung\s+bis\s+(?:zum\s+)?taupunkt\b[^|]{0,145}\babgastemperatur\b|"
         r"\breingas[- ]abwaerme\s+der\s+thermischen\s+nachverbrennung\b"),
    _medium_text_rule("Entspannungsdampf als gemeldeter Strom", STEAM,
         r"\bentspannungsdampf\s+aus\s+(?:einer\s+)?offene[nr]?\s+kondensatrueckfuehrung\b"),
    _medium_text_rule("Kondensation des benannten Kaeltemittels", REFRIGERANT,
         r"\b(?:abwaerme\s+aus\s+ammoniak[- ]?verfluessigung|"
         r"abwaerme\s+(?:(?:ergibt\s+sich|entsteht)\s+)?(?:aus|durch)\s+(?:der\s+|die\s+)?"
         r"(?:rueckkuehlung|verfluessigung)\s+von\s+verdichtetem\s+ammoniak|"
         r"abwaerme\s+aus\s+einer\s+nh3[- ]kaeltezentrale\.\s*"
         r"die\s+kondensationstemperatur\s+ist\s+das\s+massgebliche\s+temperaturniveau|"
         r"abwaerme\s+nh3[- ]kaelte\s+enthitzung)\b"),
)


_TEXT_NAMES = (
    _medium_text_rule("Benannte Abluft oder Entstaubungsluft", AIR,
         r"\b(?:hauben|maschinen|vakuum|pressen|hallen|raum|abwaerme|filter|entstaubungs)"
         r"[- ]?(?:ab)?luft(?:messung)?\b|\bschwadenluft\b"),
    _medium_text_rule("Benannter Wasserstrom", WATER,
         r"\b(?:kreislaufwasser|hafenwasser|end[- ]?abwasser|haertekesselkondensat)\b"),
    _medium_text_rule("Benannter Abgasstrom", GAS,
         r"\b(?:heizungsabgas|produktionsabgas|schornsteinabwaerme|abgaskamin)\w*"),
)


_TEXT_MODELS_WITH_DETAIL = (
    _medium_text_rule("Explizit luftgekuehlter Generator", AIR, r"\bluftgekuehlt\w*\s+(?:wasserkraft)?generato\w*"),
    _medium_text_rule("Entluefter oder benannte Luftabsaugung", AIR,
         r"\b(?:dachentluefter|abluefter|luftabsaugung)\w*"),
    _medium_text_rule("Raumlueftung", AIR,
         r"\b(?:raumlufttechnische\s+anlage|entlueftung\s+(?:der\s+)?(?:halle|produktion))\w*"),
    _medium_text_rule("Abwaermeabgabe an Luft am Splitgeraet", AIR,
         r"\babwaermepoten[tz]ial\s+wird\s+ueber\s+die\s+ausseneinheit\s+an\s+die\s+umgebungsluft\s+abgegeben\b"),
)
_TEXT_MODELS = (
    *_TEXT_MODELS_WITH_DETAIL,
    _medium_text_rule("Verdunstungskuehlung als Wasser-Modellkreis", WATER,
         r"\b(?:verdunstungs(?:kuehl)?anlage|verdunstungskuehler)\w*"),
    _medium_text_rule("Verbrennungsabgabe am Kamin", GAS,
         r"\b(?:kamin|schornstein)\w*\b[^|;]{0,130}\b(?:biomasse|erdgas|holz|heizkraftwerk|"
         r"brenner|feuerung|gasgefeuert|gasbefeuert|kesselhaus)\w*|"
         r"\b(?:biomasse|erdgas|holz|heizkraftwerk|brenner|feuerung|gasgefeuert|"
         r"gasbefeuert|kesselhaus)\w*\b[^|;]{0,130}\b(?:kamin|schornstein)\w*"),
    _medium_text_rule("Abgas der thermischen Nachverbrennung", GAS,
         r"\b(?:thermische[nr]?\s+nachverbrennung\w*|tnv|rnv)\b"),
)

_TEXT_NO_POTENTIAL = re.compile(r"\bkein\s+(?:abwaerme)?poten[tz]ial\b")
_TEXT_NON_STREAM = (
    _medium_text_rule("Explizit diffus bezeichnet", DIFFUSE, r"(?:^|\|)\s*diffus\s*(?=\||$)"),
    _medium_text_rule("Explizit fester Reststoff", "FESTSTOFF", r"\bfesten?\s+reststoffstrom\s+aus\b"),
)
_TEXT_BLOCK_ASSUMPTION = re.compile(
    r"\b(?:prozessstrom|stoffstrom|zuluft|umluft|direktverdampfer|oberflaechen|"
    r"kuehlsole|glykol|ammoniak|haerteoel|kondensationswaerme|beide\s+medien)\w*"
)
_TEXT_NEGATION = re.compile(r"\b(?:kein\w*|nicht|ohne|statt)\s+(?:\w+\s+){0,2}$")


def _normalize_medium_text(value):
    value = _normalize(value)
    for bad, clean in (("\u00e3\u00a4", "ae"), ("\u00e3\u00b6", "oe"), ("\u00e3\u00bc", "ue")):
        value = value.replace(bad, clean)
    return " ".join(value.split())


def _find_medium_text_rules(text, rules):
    return [
        (r.medium, r.name, m.group())
        for r in rules
        for m in r.pattern.finditer(text)
        if not _TEXT_NEGATION.search(text[max(0, m.start() - 35):m.start()])
    ]


def _medium_text_decision(candidates, status):
    if len({medium for medium, _, _ in candidates}) == 1:
        medium, label, evidence = candidates[0]
        return status, medium, label, evidence
    return None


def _resolve_medium_from_text(name, description, notes, initial_status):
    name, description, notes = map(_normalize_medium_text, (name, description, notes))
    text = " | ".join((name, description, notes))
    if _TEXT_NO_POTENTIAL.search(text):
        return _TEXT_OTHER, UNKNOWN, "Kein Potenzial laut Freitext", ""
    role = _find_medium_text_rules(text, _TEXT_STREAM)
    if role:
        return _medium_text_decision(role, _TEXT_EVIDENCE) or (_TEXT_OPEN, UNKNOWN, "Widerspruch ueber den Waermestrom", "")

    medium_mentions = _mentions(re.sub(r"\babwasserfrei\w*", "", text))
    named = _find_medium_text_rules(text, _TEXT_NAMES)
    explicit = _medium_text_decision(named, _TEXT_EVIDENCE)
    if explicit and set(medium_mentions).issubset({explicit[1]}) and not _NON_AIR_PROCESS.search(text):
        return explicit
    if non_stream := _medium_text_decision(_find_medium_text_rules(text, _TEXT_NON_STREAM), _TEXT_OTHER):
        if not named and set(medium_mentions).issubset({DIFFUSE}):
            return non_stream

    assumed = []
    if initial_status == MEDIUM_NO_CUE and not named and not medium_mentions and not _TEXT_BLOCK_ASSUMPTION.search(text):
        assumed = _find_medium_text_rules(name, _TEXT_MODELS)
        assumed += _find_medium_text_rules(" | ".join((description, notes)), _TEXT_MODELS_WITH_DETAIL)
    return _medium_text_decision(assumed, _TEXT_ASSUMPTION) or (_TEXT_OPEN, UNKNOWN, initial_status, "")


def _resolve_unclassified_media(result, records):
    candidates = result[MODEL_MEDIUM].eq(UNKNOWN) & result[STATUS].isin(
        [MEDIUM_NO_CUE, MEDIUM_PROCESS_UNCLEAR, "MEHRERE_MEDIEN"]
    )
    fields = [MEDIUM, STATUS, EVIDENCE, MODEL_MEDIUM, MODEL_MEDIUM_STATUS, MODEL_MEDIUM_EVIDENCE]
    updates = result.loc[candidates, fields].to_numpy(copy=True)
    texts = records.loc[candidates].itertuples(index=False, name=None)
    for pos, text in enumerate(texts):
        kind, medium, label, evidence = _resolve_medium_from_text(*text, updates[pos, 1])
        if kind == _TEXT_EVIDENCE:
            updates[pos] = [medium, MEDIUM_FROM_FREE_TEXT, f"{label}: {evidence}"] * 2
        elif kind == _TEXT_ASSUMPTION:
            updates[pos, 3:] = [medium, MODEL_MEDIUM_FROM_FREE_TEXT, f"{label}: {evidence}"]
    result.loc[candidates, fields] = updates


def classify_pfa_sources(potentials, *, overrides=None, resolve_free_text=True):
    """Keep each PfA potential, with separate reported and modeled heat carriers.

    Explicit descriptions and documented overrides take precedence over
    equipment-based assumptions. The audit can disable the rules that resolve
    otherwise unassigned carriers from additional wording in the descriptions.
    """
    if NAME not in potentials:
        raise ValueError(f"PfA data is missing {NAME!r}.")
    records = potentials.reindex(columns=[NAME, DESCRIPTION, NOTES], fill_value="")
    result = potentials.copy()
    result[[MEDIUM, STATUS, EVIDENCE]] = pd.DataFrame(
        [_classify_potential(*row) for row in records.itertuples(index=False, name=None)],
        columns=[MEDIUM, STATUS, EVIDENCE], index=records.index,
    )
    if overrides is not None:
        _apply_medium_overrides(result, overrides)
    _apply_model_medium_defaults(result, records)
    if resolve_free_text:
        _resolve_unclassified_media(result, records)
    return result


def _match_overrides(potentials, overrides, fields, label):
    columns = SOURCE_KEY + fields
    missing = set(columns).difference(overrides.columns) | set(SOURCE_KEY).difference(potentials.columns)
    if missing:
        raise ValueError(f"PfA {label} override table is missing columns: {', '.join(sorted(missing))}.")
    decisions = overrides[columns].fillna("").astype(str).apply(lambda s: s.str.strip())
    if decisions[SOURCE_KEY].eq("").any().any() or decisions.duplicated(SOURCE_KEY).any():
        raise ValueError(f"PfA {label} override table keys must be complete and unique.")

    keys = pd.MultiIndex.from_frame(potentials[SOURCE_KEY].astype(str).apply(lambda s: s.str.strip()))
    decisions = decisions.set_index(SOURCE_KEY)
    if not decisions.index.isin(keys).all():
        raise ValueError("A PfA override key does not match this export.")
    matched = keys.isin(decisions.index)
    if not keys[matched].is_unique:
        raise ValueError("A PfA override key matches multiple potential rows.")
    return matched, decisions.reindex(keys[matched])


def _apply_medium_overrides(potentials, overrides):
    fields = [MEDIUM, EVIDENCE]
    matched, decisions = _match_overrides(potentials, overrides, fields, "medium")
    if not decisions[MEDIUM].isin([*MODELED_MEDIA, DIFFUSE, UNKNOWN]).all() or decisions[EVIDENCE].eq("").any():
        raise ValueError("Each medium override needs a valid medium class and a reason.")
    potentials.loc[matched, fields] = decisions.to_numpy()
    potentials.loc[matched, STATUS] = "MANUELL_GEPRUEFT"


def _numeric_temperature(values):
    text = values.fillna("").astype(str).str.strip()
    return pd.to_numeric(text.str.replace(",", ".", regex=False), errors="coerce").astype(float)


def _screen_temperature(values):
    return values.where(values.gt(MIN_TEMPERATURE_C) & values.le(MAX_TEMPERATURE_C))


def assign_source_inlet_temperatures(potentials, *, overrides=None, band_k=None):
    """Use a constant PfA mean or a documented measurement at the recovery point.

    An optional symmetric band defines scenarios only for PfA means; it is not
    inferred from the coarser PfA temperature category or applied to measurements.
    """
    if PFA_TEMPERATURE not in potentials:
        raise ValueError(f"PfA data is missing {PFA_TEMPERATURE!r}.")
    if band_k is not None:
        band_k = float(band_k)
        if not math.isfinite(band_k) or band_k <= 0:
            raise ValueError("The inlet temperature scenario band must be finite and positive.")

    result = potentials.copy()
    raw = result[PFA_TEMPERATURE]
    inlet = _screen_temperature(_numeric_temperature(raw))
    result[INLET_TEMPERATURE] = inlet
    result[TEMPERATURE_STATUS] = IMPLAUSIBLE_TEMPERATURE
    result.loc[raw.fillna("").astype(str).str.strip().eq(""), TEMPERATURE_STATUS] = MISSING_TEMPERATURE
    result.loc[inlet.notna(), TEMPERATURE_STATUS] = PFA_MEAN
    result[TEMPERATURE_EVIDENCE] = ""
    result.loc[inlet.notna(), TEMPERATURE_EVIDENCE] = PFA_TEMPERATURE

    if overrides is not None:
        fields = [INLET_TEMPERATURE, TEMPERATURE_EVIDENCE]
        matched, decisions = _match_overrides(result, overrides, fields, "inlet temperature")
        measurement = _screen_temperature(_numeric_temperature(decisions[INLET_TEMPERATURE]))
        if measurement.isna().any() or decisions[TEMPERATURE_EVIDENCE].eq("").any():
            raise ValueError("Each inlet measurement needs a plausible temperature and documented evidence.")
        result.loc[matched, INLET_TEMPERATURE] = measurement.to_numpy()
        result.loc[matched, TEMPERATURE_EVIDENCE] = decisions[TEMPERATURE_EVIDENCE].to_numpy()
        result.loc[matched, TEMPERATURE_STATUS] = MEASURED

    if band_k is not None:
        inlet = result[INLET_TEMPERATURE]
        estimated = result[TEMPERATURE_STATUS].eq(PFA_MEAN)
        result[INLET_LOW] = _screen_temperature(inlet.where(~estimated, inlet - band_k))
        result[INLET_HIGH] = _screen_temperature(inlet.where(~estimated, inlet + band_k))
    return result


def _reference_matches(texts, patterns):
    return list(dict.fromkeys(
        (float(match["value"].replace(",", ".").replace("\u2212", "-")), match.group())
        for text in texts for pattern in patterns for match in pattern.finditer(text)
        if not match.groupdict().get("upper")
    ))


def _reported_operating_basis(texts, warm, medium):
    if pd.isna(warm):
        return [], []
    direct, offsets = [], []
    if medium == WATER:
        for text in texts:
            for match in _WATER_OPERATING_PAIR.finditer(text):
                hot = match["hot"] or match["rl"] or match["inlet"]
                cold = match["cold"] or match["vl"] or match["outlet"]
                if math.isclose(float(hot.replace(",", ".")), warm, abs_tol=0.1):
                    direct.append((float(cold.replace(",", ".")), match.group()))
        offsets = _reference_matches(texts, _WATER_DELTA)
    elif medium in (AIR, GAS):
        for text in texts:
            for match in _GAS_OR_AIR_PAIR.finditer(text):
                if math.isclose(float(match["hot"].replace(",", ".")), warm, abs_tol=0.1):
                    direct.append((float(match["cold"].replace(",", ".")), match.group()))
    return direct, offsets


def _reported_wastewater_flow(texts, medium):
    if medium != WATER:
        return math.nan, ""
    values = {float(m["flow"].replace(",", ".")): m.group() for text in texts for m in _WASTEWATER_FLOW.finditer(text)}
    if len(values) == 1:
        value, evidence = values.popitem()
        if math.isfinite(value) and value > 0:
            return value, evidence
    return math.nan, ""


def _water_flow_reference(texts, warm, power, annual_heat):
    if pd.isna(warm) or not all(math.isfinite(value) and value > 0 for value in (power, annual_heat)):
        return None
    matches = [(m["hot"], m["flow"], m["hours"], m.group()) for text in texts
               for m in _WATER_FLOW.finditer(text)]
    if len(set(matches)) != 1:
        return None
    hot, flow, hours, evidence = matches[0]
    hot = float(hot.replace(",", "."))
    flow, hours = (float(value.replace(".", "").replace(",", ".")) for value in (flow, hours))
    # The operating hours link the reported peak and annual heat to the stated flow.
    if (not math.isclose(hot, warm, abs_tol=0.1) or flow <= 0 or not 0 < hours <= 8760
            or not math.isclose(annual_heat, power * hours, rel_tol=0.02)):
        return None
    delta = power / (WATER_VOLUMETRIC_HEAT_CAPACITY * flow)
    reference = warm - delta
    return (reference, f"{evidence}; {power:g} kW; rho*cp = 1.16 kWh/(m3 K)", delta) if reference >= 0 else None


def _extract_reference(texts, pfa_warm, medium, model_medium_status, power, annual_heat):
    texts = ["" if pd.isna(text) else str(text) for text in texts]
    direct = _reference_matches(texts, _DIRECT_REFERENCE)
    direct.extend(
        (float(m["value"].replace(",", ".").replace("\u2212", "-")), m.group())
        for text in texts for pattern in _EXPLICIT_PROCESS_BASIS for m in pattern.finditer(text)
        if not m.groupdict().get("hot") or math.isclose(pfa_warm, float(m["hot"].replace(",", ".")), abs_tol=0.1)
    )
    offsets = _reference_matches(texts, (_DELTA_REFERENCE,))
    ambient = next((match.group() for text in texts for pattern in _AMBIENT_REFERENCE
                    for match in pattern.finditer(text) if not match.groupdict().get("upper")), "")
    if not direct and not offsets and not ambient:
        operating_medium = (WATER if model_medium_status == MODEL_MEDIUM_HEAT_REJECTION else medium)
        direct, offsets = _reported_operating_basis(texts, pfa_warm, operating_medium)
    evidence = "; ".join(dict.fromkeys(match for _, match in [*direct, *offsets]))
    values = {value for value, _ in direct}
    deltas = {value for value, _ in offsets}
    if len(values) > 1 or len(deltas) > 1 or (direct and offsets):
        return math.nan, REFERENCE_AMBIGUOUS, evidence, math.nan
    if direct:
        reference, status, offset = values.pop(), REFERENCE_REPORTED, math.nan
    elif offsets:
        offset = deltas.pop()
        if pd.isna(pfa_warm):
            return math.nan, REFERENCE_ANCHOR_MISSING, evidence, offset
        reference, status = pfa_warm - offset, REFERENCE_DERIVED
    else:
        if not ambient and medium == WATER:
            if inferred := _water_flow_reference(texts, pfa_warm, power, annual_heat):
                reference, evidence, offset = inferred
                return reference, REFERENCE_FLOW, evidence, offset
        status = REFERENCE_AMBIENT if ambient else REFERENCE_MISSING
        return math.nan, status, ambient, math.nan

    if (not MIN_TEMPERATURE_C < reference <= MAX_TEMPERATURE_C
            or (pd.notna(pfa_warm) and reference >= pfa_warm)):
        return math.nan, REFERENCE_IMPLAUSIBLE, evidence, offset
    return reference, status, evidence, offset


def assign_source_reference_temperatures(potentials):
    """Extract the basis of the reported PfA heat, not a technical outlet limit.

    Subtract explicit offsets from the original PfA warm mean, not from
    substituted measurements or scenario temperatures. Ambient references
    without a stated value remain unquantified.
    """
    if PFA_TEMPERATURE not in potentials:
        raise ValueError(f"PfA data is missing {PFA_TEMPERATURE!r}.")
    pfa_warm = _screen_temperature(_numeric_temperature(potentials[PFA_TEMPERATURE]))
    values = potentials.reindex(columns=[PFA_POWER, HEAT]).apply(_numeric_temperature)
    media = potentials.reindex(columns=[MEDIUM, MODEL_MEDIUM_STATUS], fill_value=UNKNOWN)
    texts = potentials.reindex(columns=[NAME, DESCRIPTION, NOTES], fill_value="")
    columns = [REFERENCE_TEMPERATURE, REFERENCE_STATUS, REFERENCE_EVIDENCE, REFERENCE_OFFSET]
    result = potentials.copy()
    result[columns] = pd.DataFrame(
        [_extract_reference(text, warm, *medium, *power_energy)
         for text, warm, medium, power_energy in zip(texts.itertuples(index=False, name=None), pfa_warm,
                                                    media.itertuples(index=False, name=None),
                                                    values.itertuples(index=False, name=None))],
        columns=columns, index=result.index,
    )
    flows = [_reported_wastewater_flow(["" if pd.isna(value) else str(value) for value in row], medium)
             for row, medium in zip(texts.itertuples(index=False, name=None), media[MEDIUM])]
    result[REPORTED_WATER_FLOW] = [flow for flow, _ in flows]
    flow_basis = result[REPORTED_WATER_FLOW].notna() & result[REFERENCE_STATUS].isin([REFERENCE_MISSING, REFERENCE_AMBIENT])
    result.loc[flow_basis, REFERENCE_STATUS] = DIRECT_FLOW
    result.loc[flow_basis, REFERENCE_EVIDENCE] = pd.Series([evidence for _, evidence in flows], index=result.index)[flow_basis]
    return result


def assign_model_reference_temperatures(potentials, *, site_annual_mean=None):
    """Use the local DWD annual mean as a heat-balance basis when PfA evidence is absent.

    The fallback applies to every classified medium, including modeled carriers.
    It is neither a measured process temperature nor a technical outlet limit.
    """
    required = {PFA_TEMPERATURE, MEDIUM, REFERENCE_TEMPERATURE, REFERENCE_STATUS, REFERENCE_EVIDENCE}
    if missing := required.difference(potentials.columns):
        raise ValueError(f"PfA reference input is missing: {', '.join(sorted(missing))}.")
    result = potentials.copy()
    warm = _screen_temperature(_numeric_temperature(result[PFA_TEMPERATURE]))
    result[MODEL_INLET] = warm
    result[MODEL_REFERENCE] = _numeric_temperature(result[REFERENCE_TEMPERATURE])
    result[MODEL_REFERENCE_STATUS] = result[REFERENCE_STATUS]
    result[MODEL_REFERENCE_SCENARIO] = ""
    result[MODEL_REFERENCE_EVIDENCE] = result[REFERENCE_EVIDENCE]

    if site_annual_mean is None:
        annual = pd.Series(math.nan, index=result.index)
    else:
        if not site_annual_mean.index.equals(result.index):
            raise ValueError("DWD annual means must align with the PfA potentials.")
        annual = _screen_temperature(_numeric_temperature(site_annual_mean))
    eligible = result[REFERENCE_STATUS].isin([REFERENCE_MISSING, REFERENCE_AMBIENT])
    known = result.get(MODEL_MEDIUM, result[MEDIUM]).isin(MODELED_MEDIA)
    candidate = eligible & known

    result.loc[eligible & ~known, MODEL_REFERENCE_STATUS] = REFERENCE_NO_CARRIER
    result.loc[candidate & warm.isna(), MODEL_REFERENCE_STATUS] = REFERENCE_NO_WARM
    result.loc[candidate & warm.notna() & annual.isna(), MODEL_REFERENCE_STATUS] = REFERENCE_NO_SITE_ANNUAL
    result.loc[candidate & annual.ge(warm), MODEL_REFERENCE_STATUS] = REFERENCE_NOT_BELOW_WARM
    valid = candidate & annual.lt(warm)
    result.loc[valid, MODEL_REFERENCE] = annual[valid]
    result.loc[valid, MODEL_REFERENCE_STATUS] = REFERENCE_SITE_ANNUAL
    result.loc[valid, MODEL_REFERENCE_SCENARIO] = "DWD_STANDORT_JAHRESMITTEL"
    result.loc[valid, MODEL_REFERENCE_EVIDENCE] = (
        "DWD CDC 1991-2020, 1-km-Raster am PLZ-Mittelpunkt; angenommener Bilanzbezug"
    )
    return result


def load_pfa_export(path, *, dwd_grid=None):
    """Load BfEE PfA reports and attach heat carriers and temperature bases.

    Reported fields and reporting guidance: https://www.bfee-online.de/pfa
    Use the DWD site annual mean as a model assumption only where a compatible
    reported reference is missing; see pfa_climate.DWD_GRID_URL.
    """
    raw = pd.read_excel(path, sheet_name=PFA_SHEET, header=1, dtype=str, keep_default_na=False)
    potentials = classify_pfa_sources(assign_pfa_sites(raw))
    potentials = assign_source_inlet_temperatures(potentials)
    potentials = assign_source_reference_temperatures(potentials)
    annual = pfa_climate.source_annual_air_mean(potentials, dwd_grid) if dwd_grid is not None else None
    return assign_model_reference_temperatures(potentials, site_annual_mean=annual)


def reference_coverage(potentials):
    """Account for reported heat by temperature basis, not for recoverable network heat."""
    heat = _numeric_temperature(potentials[HEAT])
    heat = heat.where(heat.gt(0) & heat.map(math.isfinite), 0.0)
    known = potentials[MODEL_MEDIUM].isin(MODELED_MEDIA)
    pair = potentials[MODEL_REFERENCE].lt(potentials[MODEL_INLET])
    status = potentials[MODEL_REFERENCE_STATUS]
    total = heat.sum()
    covered = pair & known

    def row(label, mask):
        energy = heat[mask].sum()
        return label, int(mask.sum()), int(mask[heat.gt(0)].sum()), energy / 1e9, 100 * energy / total if total else 0.0

    rows = [row("PfA: Zahlenwert", pair & status.eq(REFERENCE_REPORTED)),
            row("PfA: aus Differenz", pair & status.eq(REFERENCE_DERIVED)),
            row("PfA: aus Wasserstrom", pair & status.eq(REFERENCE_FLOW)),
            row("Davon PfA mit zugeordnetem Medium", covered & status.isin(
                [REFERENCE_REPORTED, REFERENCE_DERIVED, REFERENCE_FLOW])),
            row("DWD-Standortmittel (Modellannahme)", covered & status.eq(REFERENCE_SITE_ANNUAL)),
            row("Summe Temperaturpaar + zugeordnetes Medium", covered),
            row("Davon Wasser/Luft/Rauch-/Prozessgas", covered & potentials[MODEL_MEDIUM].isin([WATER, AIR, GAS])),
            row("Kein Temperaturpaar mit zugeordnetem Medium", ~covered),
            row("PfA gesamt", pd.Series(True, index=potentials.index))]
    if PFA_POWER in potentials:
        peak = _numeric_temperature(potentials[PFA_POWER])
        # Two percent tolerance avoids flagging mere differences in rounding.
        rows.append(row("Davon mit Paar: E_Jahr > 1,02 x P_max x 8760 h",
                        covered & peak.gt(0) & heat.gt(1.02 * peak * 8760)))
    return pd.DataFrame(rows, columns=["Datenbasis", "Meldungen", "Mit_Jahreswaerme", "TWh_a", "Anteil_pct"])


def reference_priority_coverage(potentials):
    """Report the PfA evidence and DWD fallback, including direct flow without a pair."""
    heat = _numeric_temperature(potentials[HEAT])
    heat = heat.where(heat.gt(0) & heat.map(math.isfinite), 0.0)
    status = potentials[MODEL_REFERENCE_STATUS]
    pair = potentials[MODEL_REFERENCE].lt(potentials[MODEL_INLET])
    reported = pair & status.isin([REFERENCE_REPORTED, REFERENCE_DERIVED, REFERENCE_FLOW])
    flow = status.eq(DIRECT_FLOW) & potentials[MODEL_INLET].notna()
    weather = pair & status.eq(REFERENCE_SITE_ANNUAL)
    rows = []
    total_heat = heat.sum()
    for label, mask in (
        ("PfA Zahlenwert", reported & status.eq(REFERENCE_REPORTED)),
        ("PfA Temperaturdifferenz", reported & status.eq(REFERENCE_DERIVED)),
        ("PfA passender Wasserstrom", flow | (reported & status.eq(REFERENCE_FLOW))),
        *((f"DWD Standortmittel {medium}", weather & potentials[MODEL_MEDIUM].eq(medium))
          for medium in MODELED_MEDIA),
        ("Summe PfA-Belege und DWD", reported | flow | weather),
    ):
        covered_heat = heat[mask].sum()
        rows.append((label, int(mask.sum()), 100 * mask.mean(), covered_heat / 1e9,
                     100 * covered_heat / total_heat if total_heat else 0.0))
    return pd.DataFrame(rows, columns=["Datenbasis", "Meldungen", "Meldungen_pct", "TWh_a", "Jahreswaerme_pct"])


def reference_scenario_summary(potentials):
    valid = (potentials[MODEL_REFERENCE].lt(potentials[MODEL_INLET])
             & potentials[MODEL_MEDIUM].isin(MODELED_MEDIA)
             & potentials[MODEL_REFERENCE_SCENARIO].ne(""))
    heat = _numeric_temperature(potentials[HEAT])
    heat = heat.where(heat.gt(0) & heat.map(math.isfinite), 0.0)
    grouped = potentials.loc[valid].assign(_heat_twh=heat[valid] / 1e9).groupby(MODEL_REFERENCE_SCENARIO)
    return grouped.agg(Meldungen=("_heat_twh", "size"), TWh_a=("_heat_twh", "sum"))


def medium_summary(potentials):
    heat = pd.to_numeric(potentials[HEAT], errors="coerce")
    grouped = potentials.assign(_heat=heat.where(heat > 0)).groupby(MEDIUM)
    summary = grouped.size().rename("Potenziale").to_frame()
    summary["Jahreswaerme_kWh_a"] = grouped["_heat"].sum(min_count=1)
    summary["Ohne_positive_Jahreswaerme"] = grouped["_heat"].size() - grouped["_heat"].count()
    return summary.reindex([*MODELED_MEDIA, DIFFUSE, UNKNOWN], fill_value=0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="PfA CSV with site IDs and optional industry codes")
    parser.add_argument("output", type=Path, help="New CSV with medium, inlet and reference temperatures")
    parser.add_argument("--medium-overrides", type=Path, help="Optional semicolon-separated manual decisions")
    parser.add_argument("--inlet-temperatures", type=Path,
                        help="CSV with potential IDs, Quelle_T_ein_C and Quelle_T_ein_Beleg")
    parser.add_argument("--temperature-band-k", type=float,
                        help="Optional shift in K for the low and high scenarios of PfA means")
    parser.add_argument("--dwd-grid", type=Path, nargs="?", const=DEFAULT_DWD_GRID,
                        help="Use a local DWD grid (default with no path: waste_heat/inputs); "
                             f"source: {pfa_climate.DWD_GRID_URL}")
    args = parser.parse_args()

    options = {"sep": ";", "dtype": str, "keep_default_na": False, "encoding": "utf-8-sig"}
    potentials = pd.read_csv(args.input, **options)
    overrides = pd.read_csv(args.medium_overrides, **options) if args.medium_overrides else None
    measured = pd.read_csv(args.inlet_temperatures, **options) if args.inlet_temperatures else None
    result = classify_pfa_sources(potentials, overrides=overrides)
    result = assign_source_inlet_temperatures(result, overrides=measured, band_k=args.temperature_band_k)
    result = assign_source_reference_temperatures(result)
    annual = pfa_climate.source_annual_air_mean(result, args.dwd_grid) if args.dwd_grid else None
    result = assign_model_reference_temperatures(result, site_annual_mean=annual)
    summary = medium_summary(result)
    result.to_csv(args.output, sep=";", encoding="utf-8-sig", index=False, mode="x")
    print(summary.to_string())
    print(result[MODEL_MEDIUM_STATUS].value_counts().to_string())
    print(result[TEMPERATURE_STATUS].value_counts().to_string())
    print(result[REFERENCE_STATUS].value_counts().to_string())
    print(result[MODEL_REFERENCE_STATUS].value_counts().to_string())
    print(reference_coverage(result).to_string(index=False))
    if annual is not None:
        print(reference_priority_coverage(result).to_string(index=False))
    print(reference_scenario_summary(result).to_string())


if __name__ == "__main__":
    main()
