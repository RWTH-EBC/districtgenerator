"""
Roof segments of a building from the scenario file (compas, e.g. from 3D city models).

The columns hold one entry per roof segment, separated by ``|``, e.g. ``surfaceAreaSuitableForSolarPV`` =
``"42.0|38.5"``. The areas are net module areas, ``roofInclination`` is the tilt (beta) and ``cardinalDirection``
the azimuth (gamma, 0 = south) of each segment. They are used for the PV calculation with several roof surfaces;
if they are missing or cannot be used, the standard PV calculation with the TABULA roof applies.
"""
import math
from numbers import Real

ROOF_COLUMNS = ("roofShape", "cardinalDirection", "roofInclination", "surfaceAreaSuitableForSolarPV")


def split_segments(value):
    """
    Split a ``|``-separated scenario value into its entries.

    pandas reads a single segment as a number and an empty cell as NaN; both are handled.

    Returns
    -------
    list of str
        Entries without surrounding blanks; empty for None, NaN or an empty string.
    """
    if value is None or (isinstance(value, Real) and not isinstance(value, bool) and math.isnan(value)):
        return []
    entries = [entry.strip() for entry in str(value).split("|")]
    return [entry for entry in entries if entry]


def roof_segments(features):
    """
    Roof segments of a building.

    Parameters
    ----------
    features : dict or pandas.Series
        Features of the building (one row of the scenario file).

    Returns
    -------
    tuple of (dict or None, str or None)
        ``(segments, None)`` with the lists ``areas`` (m²), ``betas`` (°), ``gammas`` (°) and ``shapes``;
        ``(None, None)`` if the building has no roof data;
        ``(None, problem)`` if the data cannot be used (entries not numeric, lists of different length or
        no area > 0). In both latter cases the standard PV calculation applies.
    """
    raw = {column: split_segments(features.get(column)) for column in ROOF_COLUMNS}
    if not any(raw[column] for column in ROOF_COLUMNS[1:]):
        return None, None

    numbers = {}
    for column in ROOF_COLUMNS[1:]:
        try:
            numbers[column] = [float(entry) for entry in raw[column]]
        except ValueError:
            numbers[column] = None
        if numbers[column] is None or not all(math.isfinite(number) for number in numbers[column]):
            return None, f"{column} {features.get(column)!r} is not a list of numbers"

    areas = numbers["surfaceAreaSuitableForSolarPV"]
    betas = numbers["roofInclination"]
    gammas = numbers["cardinalDirection"]
    if not len(areas) == len(betas) == len(gammas):
        return None, (f"roof segment lists differ in length (areas {len(areas)}, inclinations {len(betas)}, "
                      f"directions {len(gammas)})")
    if sum(areas) <= 0:
        return None, "no roof segment with a PV area > 0"

    return {"areas": areas, "betas": betas, "gammas": gammas, "shapes": raw["roofShape"]}, None
