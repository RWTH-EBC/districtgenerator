"""
Optional building data from the scenario file: number of floors, building height, flats and occupants.

All columns are optional. Missing values are estimated as before (floors from the floor area per storey,
floor height from the construction year, flats and occupants from statistics). Invalid or inconsistent
values are logged and replaced by the fallback described in each function, the run is not stopped.
"""
import ast
import logging
import math
from numbers import Real

logger = logging.getLogger(__name__)

OPTIONAL_BUILDING_DATA_COLUMNS = ("number_of_floors", "height", "nb_flats", "nb_occ")

# Plausible height of one storey in m; outside this range the height of the scenario is not used
FLOOR_HEIGHT_RANGE = (2.5, 4.0)
# Occupants per flat supported by the occupancy and electricity models (richardsonpy, Stromspiegel)
OCCUPANTS_PER_FLAT_RANGE = (1, 5)
# Occupants per flat if the given occupants do not match the number of flats
FALLBACK_OCCUPANTS_PER_FLAT = 2


def _is_missing(value):
    """True for None, empty strings and NaN."""
    return value is None or (isinstance(value, str) and value.strip() == "") or \
        (isinstance(value, Real) and not isinstance(value, bool) and math.isnan(value))


def _whole_number(value):
    """Return value as int if it is a whole number, otherwise None."""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or not number.is_integer():
        return None
    return int(number)


def _building_label(features):
    """Building id and type for log messages."""
    return f"Building {features.get('id', '?')} ({features.get('building', '?')})"


def number_of_floors(features):
    """
    Number of floors given in the scenario.

    Parameters
    ----------
    features : dict or pandas.Series
        Features of the building (one row of the scenario file).

    Returns
    -------
    int or None
        Number of floors, or None if the column is missing, empty or invalid (then the number of floors is
        estimated from the floor area). Invalid values (not a whole number >= 1) are logged.
    """
    value = features.get("number_of_floors")
    if _is_missing(value):
        return None
    floors = _whole_number(value)
    if floors is None or floors < 1:
        logger.warning(f"{_building_label(features)}: number_of_floors {value!r} is not a whole number >= 1, "
                       f"the number of floors is estimated from the floor area.")
        return None
    return floors


def floor_height(features, floors):
    """
    Height of one storey from the building height of the scenario.

    Parameters
    ----------
    features : dict or pandas.Series
        Features of the building (one row of the scenario file).
    floors : int
        Number of floors of the building (given or estimated).

    Returns
    -------
    float or None
        ``height / floors``, or None if the height is missing, invalid or gives a storey height outside
        ``FLOOR_HEIGHT_RANGE`` (then the storey height follows from the construction year).
    """
    value = features.get("height")
    if _is_missing(value):
        return None
    try:
        height = float(value)
    except (TypeError, ValueError):
        height = math.nan
    if math.isnan(height) or height <= 0:
        logger.warning(f"{_building_label(features)}: height {value!r} is not a number > 0, "
                       f"the floor height follows from the construction year.")
        return None
    height_of_floors = height / floors
    low, high = FLOOR_HEIGHT_RANGE
    if not low <= height_of_floors <= high:
        # Expected for many real buildings (height including roof, basements), therefore only DEBUG
        logger.debug(f"{_building_label(features)}: height {height:g} m / {floors} floors = "
                     f"{height_of_floors:.2f} m per floor is outside {low}-{high} m, "
                     f"the floor height follows from the construction year.")
        return None
    return height_of_floors


def _parse_occupants(value):
    """Return the occupants per flat as a list of int, or None if the value cannot be read."""
    if isinstance(value, str):
        try:
            value = ast.literal_eval(value.strip())
        except (ValueError, SyntaxError):
            return None
    if isinstance(value, (list, tuple)):
        occupants = [_whole_number(x) for x in value]
        return None if not occupants or None in occupants else occupants
    occupants = _whole_number(value)
    return None if occupants is None else [occupants]


def flats_and_occupants(features):
    """
    Number of flats and occupants per flat given in the scenario (residential buildings only).

    ``nb_flats`` is a whole number >= 1. ``nb_occ`` lists the occupants per flat, e.g. ``[2, 3]`` (one entry
    per flat, each between 1 and 5); a single number is read as a list with one entry.

    Parameters
    ----------
    features : dict or pandas.Series
        Features of the building (one row of the scenario file).

    Returns
    -------
    tuple of (int or None, list of int or None)
        ``(nb_flats, nb_occ)``:

        - ``(None, None)``: no valid number of flats; flats and occupants are estimated. Invalid ``nb_flats``
          and ``nb_occ`` without ``nb_flats`` are logged.
        - ``(nb_flats, None)``: only the number of flats is given; occupants are drawn per flat.
        - ``(nb_flats, nb_occ)``: both given. If ``nb_occ`` cannot be read, does not have one entry per flat
          or an entry is outside 1-5, this is logged and every flat gets ``FALLBACK_OCCUPANTS_PER_FLAT``.
    """
    flats_value, occ_value = features.get("nb_flats"), features.get("nb_occ")
    label = _building_label(features)

    if _is_missing(flats_value):
        if not _is_missing(occ_value):
            logger.warning(f"{label}: nb_occ {occ_value!r} is ignored because nb_flats is missing; "
                           f"flats and occupants are estimated.")
        return None, None

    nb_flats = _whole_number(flats_value)
    if nb_flats is None or nb_flats < 1:
        logger.warning(f"{label}: nb_flats {flats_value!r} is not a whole number >= 1; "
                       f"flats and occupants are estimated.")
        return None, None

    if _is_missing(occ_value):
        return nb_flats, None

    nb_occ = _parse_occupants(occ_value)
    low, high = OCCUPANTS_PER_FLAT_RANGE
    if nb_occ is None:
        problem = "cannot be read as a list of whole numbers"
    elif len(nb_occ) != nb_flats:
        problem = f"has {len(nb_occ)} entries for {nb_flats} flats"
    elif not all(low <= occ <= high for occ in nb_occ):
        problem = f"has entries outside {low}-{high} occupants per flat"
    else:
        return nb_flats, nb_occ

    logger.warning(f"{label}: nb_occ {occ_value!r} {problem}; "
                   f"using {FALLBACK_OCCUPANTS_PER_FLAT} occupants per flat.")
    return nb_flats, [FALLBACK_OCCUPANTS_PER_FLAT] * nb_flats
