"""
Validation of the scenario file before the district is generated.

Invalid values stop the run with one ``ValueError`` that lists every error with building id, column,
given value and allowed values. Values that are valid but implausible only raise a warning.
"""
import logging
import math
import warnings
from numbers import Real

import pandas as pd

from districtgenerator.buildings.typology.retrofit_components import COMPONENT_COLUMNS, PARTIAL_COLUMN
from districtgenerator.buildings.building_data import OPTIONAL_BUILDING_DATA_COLUMNS
from districtgenerator.buildings.roof_segments import ROOF_COLUMNS, roof_segments
from districtgenerator.energy_systems.technologies import HEATING_CONCEPTS, get_heating_candidates

logger = logging.getLogger(__name__)

REQUIRED_COLUMNS = ("id", "building", "year", "retrofit", "construction_type", "night_setback", "area", "heater",
                    "cooling", "EV", "f_TES", "f_BAT", "f_PV1", "f_PV2", "f_STC", "gamma_PV", "ev_charging")
# Retrofit level per envelope component and random partial retrofit (residential buildings only)
COMPONENT_RETROFIT_COLUMNS = tuple(COMPONENT_COLUMNS.values())
# compas (aix-heat-dev): a scenario with the column f_PV needs no f_PV1/f_PV2. f_PV is the PV share for the
# standard PV calculation; with roof segments (ROOF_COLUMNS) PV is placed on their net areas.
PV_SIDE_COLUMNS = ("f_PV1", "f_PV2")
COMPAS_PV_COLUMN = "f_PV"
# compas (aix-heat-dev): measured U-values per building, kept as legacy input (currently not used)
U_VALUE_COLUMNS = ("thermalTransmittanceFacade", "thermalTransmittanceWindow", "thermalTransmittanceRoof",
                   "thermalTransmittanceFloor")
# gmlId identifies the building in other data sources and is copied into the static profile file.
# Building data columns (floors, height, flats, occupants) are checked when the buildings are created:
# invalid values are logged and replaced by estimates, see buildings/building_data.py
OPTIONAL_COLUMNS = ("dhw_heater", "cooler", "position", "mean_drawoff_dhw", "fixed_floors", "gmlId") \
    + OPTIONAL_BUILDING_DATA_COLUMNS + (COMPAS_PV_COLUMN,) + ROOF_COLUMNS + U_VALUE_COLUMNS + COMPONENT_RETROFIT_COLUMNS + (PARTIAL_COLUMN,)

RESIDENTIAL_TYPES = ("SFH", "TH", "MFH", "AB")
# Single heater values besides HEATING_CONCEPTS: district heating (DH) and local heat network (heat_grid)
GRID_HEATERS = ("DH", "heat_grid")
DHW_HEATERS = ("EH_DHW",)
COOLERS = ("CC", "cooling_grid")
EV_CHARGING_MODES = ("on_demand", "bi_directional", "intelligent")
SWITCHES = (0, 1)
MIN_YEAR = 1860

# Hard limits (error) as (minimum, maximum), None for an open side. Minimums in EXCLUSIVE_MIN are excluded.
EXCLUSIVE_MIN = ("area",)
HARD_RANGES = {
    "year": (MIN_YEAR, None),
    "area": (0, None),
    "EV": (0, 1),
    "f_TES": (0, None),
    "f_BAT": (0, None),
    "f_PV1": (0, 1),
    "f_PV2": (0, 1),
    "f_PV": (0, 1),
    "f_STC": (0, 1),
}
# Plausible ranges (warning only)
PLAUSIBLE_RANGES = {
    "year": (MIN_YEAR, pd.Timestamp.now().year),
    "area": (20, 100000),
    "f_TES": (0, 200),
    "f_BAT": (0, 5),
    "gamma_PV": (-180, 180),
}
UNITS = {"area": " m²", "f_TES": " l/kW", "f_BAT": " Wh/W", "gamma_PV": "°"}


def _is_missing(value):
    """True for None, empty strings and NaN."""
    return value is None or (isinstance(value, str) and value.strip() == "") or \
        (isinstance(value, Real) and math.isnan(value))


def _as_number(value):
    """Return value as float, or None if it is not numeric."""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(number) else number


def _range_text(column, low, high, exclusive_min=False):
    """Readable range, e.g. '0 <= EV <= 1'."""
    unit = UNITS.get(column, "")
    low_sign = "<" if exclusive_min else "<="
    if high is None:
        return f"{column} {low_sign.replace('<', '>')} {low:g}{unit}"
    return f"{low:g} {low_sign} {column} <= {high:g}{unit}"


def _in_range(number, low, high, exclusive_min=False):
    """True if low <= number <= high (low < number for exclusive_min), None meaning no limit."""
    above_low = low is None or (number > low if exclusive_min else number >= low)
    return above_low and (high is None or number <= high)


def _check_building_type(value, building_types):
    """Return an error text for an invalid building type, or None."""
    allowed = (f"one of {list(building_types)} or a mixed type 'A+B' with one residential part "
               f"({', '.join(RESIDENTIAL_TYPES)}), e.g. 'MFH+RETAIL'")
    parts = [part.strip() for part in str(value).split("+")]
    if len(parts) == 1 and parts[0] in building_types:
        return None
    if len(parts) == 2 and all(part in building_types for part in parts) \
            and any(part in RESIDENTIAL_TYPES for part in parts):
        return None
    return allowed


def _check_heater(value):
    """Return an error text for an invalid heater selection, or None."""
    try:
        candidates = get_heating_candidates(value)
    except ValueError:
        return f"a candidate list such as 'opt:[HP,BOI]' with candidates from {list(HEATING_CONCEPTS)}"
    if candidates is None and str(value).strip() not in HEATING_CONCEPTS + GRID_HEATERS:
        return (f"one of {list(HEATING_CONCEPTS + GRID_HEATERS)} (DH = district heating, heat_grid = local "
                f"heat network), 'opt' or a candidate list such as 'opt:[HP,BOI]'")
    return None


def _check_component_retrofit(features, error, retrofit_levels):
    """
    Check the combination of the component retrofit columns with building type and retrofit level.

    The single values are checked with the other choices. Component levels and ``partial_retrofit = 1`` need a
    residential building (or a mixed building with a residential part). ``partial_retrofit = 1`` needs
    ``retrofit = 0`` and excludes the component columns.

    ``retrofit`` is the lowest retrofit level of the envelope, because it sets the heating curve (supply
    temperature): the heating system has to cover the weakest component. Component levels must therefore not be
    lower than ``retrofit``, and if all component columns are set, at least one must equal ``retrofit``.
    """
    given = [column for column in COMPONENT_RETROFIT_COLUMNS
             if column in features.index and not _is_missing(features[column])]
    partial = _as_number(features.get(PARTIAL_COLUMN)) == 1
    if not given and not partial:
        return

    parts = [part.strip() for part in str(features.get("building", "")).split("+")]
    if not any(part in RESIDENTIAL_TYPES for part in parts):
        for column in given + ([PARTIAL_COLUMN] if partial else []):
            error(column, features[column], f"only for residential buildings ({', '.join(RESIDENTIAL_TYPES)}) "
                                            f"or mixed buildings with a residential part")
        return

    if partial:
        if _as_number(features.get("retrofit")) != 0:
            error(PARTIAL_COLUMN, features[PARTIAL_COLUMN], "partial_retrofit = 1 only with retrofit = 0")
        for column in given:
            error(column, features[column], "empty if partial_retrofit = 1 (the components are drawn)")
        return

    # retrofit is the lowest level of the envelope (it sets the heating curve); invalid levels are reported above
    building_level = _as_number(features.get("retrofit"))
    if building_level not in retrofit_levels:
        return
    levels = {column: _as_number(features[column]) for column in given}
    for column, level in levels.items():
        if level in retrofit_levels and level < building_level:
            error(column, features[column], f">= retrofit ({building_level:g}); retrofit is the lowest level of "
                                            f"the envelope and sets the heating curve")
    if len(given) == len(COMPONENT_RETROFIT_COLUMNS) and all(level in retrofit_levels and level > building_level
                                                             for level in levels.values()):
        error("retrofit", features["retrofit"], f"lowest component level ({min(levels.values()):g}) if all "
                                                f"component columns are set")


def validate_scenario(scenario, building_types, retrofit_levels, construction_types, scenario_name="scenario"):
    """
    Check the scenario file of a district before buildings and demands are generated.

    Parameters
    ----------
    scenario : pandas.DataFrame
        Scenario file as read by ``load_scenario`` (one row per building).
    building_types : sequence of str
        Allowed building type abbreviations (``buildings_short``).
    retrofit_levels : sequence of int
        Allowed retrofit levels (``retrofit_short``).
    construction_types : sequence of int
        Allowed construction types (``construction_type_short``).
    scenario_name : str, optional
        Name of the scenario file, used in the messages.

    Returns
    -------
    list of str
        Warnings for valid but implausible values (also issued with ``warnings.warn``).

    Raises
    ------
    ValueError
        If the file contains invalid values. The message lists all errors.
    """
    errors = []
    implausible = []
    unusable_roofs = []

    required = REQUIRED_COLUMNS
    if COMPAS_PV_COLUMN in scenario.columns:
        required = tuple(column for column in REQUIRED_COLUMNS if column not in PV_SIDE_COLUMNS) \
            + (COMPAS_PV_COLUMN,)

    missing_columns = [column for column in required if column not in scenario.columns]
    if missing_columns:
        errors.append(f"Missing columns {missing_columns}; required columns are {list(required)}")
    unknown_columns = [column for column in scenario.columns
                       if column not in REQUIRED_COLUMNS + OPTIONAL_COLUMNS]
    if unknown_columns:
        implausible.append(f"Unknown columns {unknown_columns} are ignored; optional columns are "
                           f"{list(OPTIONAL_COLUMNS)}")

    if "id" in scenario.columns:
        ids = scenario["id"]
        duplicates = sorted(set(ids[ids.duplicated()].tolist()))
        if duplicates:
            errors.append(f"Column 'id': duplicate ids {duplicates}, every building needs a unique id")

    choices = {
        "retrofit": list(retrofit_levels),
        "construction_type": list(construction_types),
        "night_setback": list(SWITCHES),
        "cooling": list(SWITCHES),
        PARTIAL_COLUMN: list(SWITCHES),
        **{column: list(retrofit_levels) for column in COMPONENT_RETROFIT_COLUMNS},
    }

    for position, (_, features) in enumerate(scenario.iterrows()):
        building_id = features["id"] if "id" in features and not _is_missing(features["id"]) else f"row {position + 1}"

        def error(column, value, allowed):
            errors.append(f"Building {building_id}, column '{column}': got {value!r}, allowed: {allowed}")

        def check(column):
            """Return the value of a present column, or None if the column is missing."""
            if column not in features.index:
                return None
            value = features[column]
            if _is_missing(value):
                if column in required:
                    error(column, "", "a value (cell must not be empty)")
                return None
            return value

        def warn_if_implausible(column, value, number):
            if column in PLAUSIBLE_RANGES and not _in_range(number, *PLAUSIBLE_RANGES[column]):
                implausible.append(f"Building {building_id}, column '{column}': {value!r} is outside the "
                                   f"plausible range {_range_text(column, *PLAUSIBLE_RANGES[column])}")

        value = check("building")
        if value is not None:
            allowed = _check_building_type(value, building_types)
            if allowed:
                error("building", value, allowed)

        for column, allowed in choices.items():
            value = check(column)
            if value is not None:
                number = _as_number(value)
                if number is None or number not in allowed:
                    error(column, value, allowed)

        for column, (low, high) in HARD_RANGES.items():
            value = check(column)
            if value is None:
                continue
            number = _as_number(value)
            exclusive = column in EXCLUSIVE_MIN
            if number is None or not _in_range(number, low, high, exclusive):
                error(column, value, f"a number with {_range_text(column, low, high, exclusive)}")
            elif column == "year" and not number.is_integer():
                error(column, value, "a whole year, e.g. 1970")
            else:
                warn_if_implausible(column, value, number)

        value = check("gamma_PV")
        if value is not None:
            number = _as_number(value)
            if number is None:
                error("gamma_PV", value, "an azimuth angle in degrees (0 = south, east negative, west positive)")
            else:
                warn_if_implausible("gamma_PV", value, number)

        _check_component_retrofit(features, error, list(retrofit_levels))

        f_pv1, f_pv2 = _as_number(features.get("f_PV1")), _as_number(features.get("f_PV2"))
        if f_pv1 is not None and f_pv2 is not None and 0 <= f_pv1 <= 1 and 0 <= f_pv2 <= 1 and f_pv1 + f_pv2 > 1:
            error("f_PV1 + f_PV2", round(f_pv1 + f_pv2, 6), "f_PV1 + f_PV2 <= 1")

        # compas: f_PV and f_STC share the roof; more than the whole roof is only a warning (as before)
        f_pv, f_stc = _as_number(features.get(COMPAS_PV_COLUMN)), _as_number(features.get("f_STC"))
        if f_pv is not None and f_stc is not None and 0 <= f_pv <= 1 and 0 <= f_stc <= 1 and f_pv + f_stc > 1:
            implausible.append(f"Building {building_id}: f_PV + f_STC = {round(f_pv + f_stc, 6)} > 1, the PV and "
                               f"solar thermal areas together exceed the roof area")

        # compas: roof segments that cannot be used fall back to the standard PV calculation
        _, problem = roof_segments(features)
        if problem:
            unusable_roofs.append(f"{building_id} ({problem})")

        heater = check("heater")
        if heater is not None:
            allowed = _check_heater(heater)
            if allowed:
                error("heater", heater, allowed)

        value = check("dhw_heater")
        if value is not None and value not in DHW_HEATERS:
            error("dhw_heater", value, f"0 or empty (none), 1 or {list(DHW_HEATERS)}")

        value = check("cooler")
        if value is not None and value not in COOLERS:
            error("cooler", value, f"{list(COOLERS)} or empty (default by heater)")

        value = check("ev_charging")
        if value is not None and value not in EV_CHARGING_MODES:
            error("ev_charging", value, list(EV_CHARGING_MODES))

    if unusable_roofs:
        implausible.append(f"Roof segments of {len(unusable_roofs)} building(s) cannot be used, the standard PV "
                           f"calculation applies: {'; '.join(unusable_roofs)}")

    for message in implausible:
        warnings.warn(f"Scenario '{scenario_name}': {message}", UserWarning, stacklevel=2)

    if errors:
        message = f"Invalid scenario file '{scenario_name}' ({len(errors)} error{'s' if len(errors) > 1 else ''}):\n" \
                  + "\n".join(f"  {e}" for e in errors)
        logger.error(message)
        raise ValueError(message)

    return implausible
