"""
Retrofit levels of the single envelope components of residential buildings.

By default all envelope components of a residential building get the retrofit level of the building (scenario
column ``retrofit``). The optional scenario columns ``retrofit_wall``, ``retrofit_window``, ``retrofit_roof`` and
``retrofit_floor`` set the level of one component. With ``partial_retrofit = 1`` the retrofitted components of a
partially retrofitted building are drawn at random:

- number of retrofit measures (1, 2 or 3) according to IWU (2018), Table 64,
- retrofitted components according to the component preferences of IWU (2018), Table 63,
  drawn without replacement.

Drawn components get the retrofit level ``PARTIAL_LEVEL`` (usual refurbishment), all others stay in the existing
state (level 0).

Source: H. Cischinsky and N. Diefenbach, "Datenerhebung Wohngebäudebestand 2016 - Datenerhebung zu den energetischen
Merkmalen und Modernisierungsraten im deutschen und hessischen Wohngebäudebestand", Institut Wohnen und Umwelt (IWU),
Darmstadt, 2018. https://www.iwu.de/forschung/gebaeudebestand/sanierungsrate/
"""
import logging
import math

logger = logging.getLogger(__name__)

# Envelope components with their own retrofit level
COMPONENTS = ("wall", "window", "roof", "floor")
# Scenario column with the retrofit level of each component
COMPONENT_COLUMNS = {component: f"retrofit_{component}" for component in COMPONENTS}
# Scenario column that switches on the random assignment of a partial retrofit
PARTIAL_COLUMN = "partial_retrofit"
# Retrofit level of the drawn components of a partial retrofit (1 = usual refurbishment)
PARTIAL_LEVEL = 1

# IWU (2018), Table 64: probability that a partially retrofitted building has one, two or three retrofit measures
MEASURE_COUNT_PROBABILITIES = {1: 0.7193, 2: 0.2229, 3: 0.0578}

# IWU (2018), Table 63: preferences for the retrofitted components. For one measure the values are the selection
# probabilities; for two and three measures they are the weights for drawing without replacement.
COMPONENT_WEIGHTS = {
    1: {"wall": 0.099327, "window": 0.6633, "roof": 0.191919, "floor": 0.045455},
    2: {"wall": 0.189078, "window": 0.414563, "roof": 0.305931, "floor": 0.090429},
    3: {"wall": 0.189078, "window": 0.414563, "roof": 0.305931, "floor": 0.090429},
}

# TEASER construction data of the residential retrofit levels (``retrofit_long``)
TEASER_CONSTRUCTION_DATA = {"tabula_retrofit": "tabula_de_retrofit",
                            "tabula_adv_retrofit": "tabula_de_adv_retrofit"}


def _is_missing(value):
    """True for None, empty strings and NaN."""
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ""
    try:
        return math.isnan(value)
    except TypeError:
        return False


def construction_data_of_level(level, bldgs):
    """
    Return the TEASER construction data of a residential retrofit level.

    Parameters
    ----------
    level : int
        Retrofit level from ``retrofit_short``, e.g. 0, 1 or 2.
    bldgs : dict
        Design building data with ``retrofit_short`` and ``retrofit_long``.

    Returns
    -------
    str
        ``"tabula_de_standard"``, ``"tabula_de_retrofit"`` or ``"tabula_de_adv_retrofit"``.
    """
    level_long = bldgs["retrofit_long"][bldgs["retrofit_short"].index(level)]
    return TEASER_CONSTRUCTION_DATA.get(level_long, "tabula_de_standard")


def draw_partial_components(rng):
    """
    Draw the retrofitted components of a partially retrofitted building.

    Parameters
    ----------
    rng : random.Random or module random
        Random source.

    Returns
    -------
    list of str
        One to three different components from ``COMPONENTS``.
    """
    counts = list(MEASURE_COUNT_PROBABILITIES)
    number_of_measures = rng.choices(counts, weights=[MEASURE_COUNT_PROBABILITIES[n] for n in counts], k=1)[0]

    remaining = list(COMPONENTS)
    selected = []
    for _ in range(number_of_measures):
        weights = [COMPONENT_WEIGHTS[number_of_measures][component] for component in remaining]
        component = rng.choices(remaining, weights=weights, k=1)[0]
        selected.append(component)
        remaining.remove(component)
    return selected


def resolve_component_levels(features, rng):
    """
    Return the retrofit level of each envelope component of a residential building.

    A component column (e.g. ``retrofit_wall``) sets the level of its component; without it the component gets
    the building level ``retrofit``. With ``partial_retrofit = 1`` the retrofitted components are drawn with
    ``draw_partial_components``. The random source is only used in this case.

    Parameters
    ----------
    features : dict or pandas.Series
        Building features from the scenario file.
    rng : random.Random or module random
        Random source for a partial retrofit.

    Returns
    -------
    dict
        Retrofit level per component, keys ``COMPONENTS``.
    """
    building_level = int(features["retrofit"])

    partial = features.get(PARTIAL_COLUMN)
    if not _is_missing(partial) and int(partial) == 1:
        selected = draw_partial_components(rng)
        levels = {component: PARTIAL_LEVEL if component in selected else building_level
                  for component in COMPONENTS}
        logger.debug(f"Building {features.get('id')}: partial retrofit of {selected}")
        return levels

    levels = {}
    for component, column in COMPONENT_COLUMNS.items():
        value = features.get(column)
        levels[component] = building_level if _is_missing(value) else int(value)
    return levels


def component_construction_data(levels, bldgs):
    """
    Return the TEASER construction data of each envelope component.

    Parameters
    ----------
    levels : dict
        Retrofit level per component, as returned by ``resolve_component_levels``.
    bldgs : dict
        Design building data with ``retrofit_short`` and ``retrofit_long``.

    Returns
    -------
    dict
        TEASER construction data per component, keys ``COMPONENTS``.
    """
    return {component: construction_data_of_level(level, bldgs) for component, level in levels.items()}
