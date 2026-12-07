# -*- coding: utf-8 -*-
"""
Tests of the compas scenario columns of aix-heat-dev: f_PV instead of f_PV1/f_PV2, roof segments, legacy U-values,
and the geometry drawn from the gmlId (GEOMETRY_SEED_FROM_GML_ID).
"""
import hashlib
import math
import random
import types
import warnings

import pandas as pd
import pytest

from districtgenerator.buildings.roof_segments import roof_segments, split_segments
from districtgenerator.buildings.scenario_validation import validate_scenario
from districtgenerator.settings.defaults import DesignBuildingConfig, Scenario
from districtgenerator.utilities.randomness import building_seed, geometry_random, gml_id_seed

CONFIG = DesignBuildingConfig()

# Row as written by compas (src/utils/results_processing.py: parse_building)
COMPAS_ROW = {"id": 0, "gmlId": "DENW_0001", "building": "MFH", "year": 1970, "construction_type": 2,
              "night_setback": 0, "retrofit": 0, "cooling": 1, "area": 600, "number_of_floors": 3, "height": 9.0,
              "heater": "BOI", "EV": 0, "f_TES": 35.0, "f_BAT": 1.0, "f_PV": 0.5, "f_STC": 0.3, "gamma_PV": 0.0,
              "ev_charging": "on_demand", "nb_occ": "[2, 3]", "nb_flats": 2,
              "thermalTransmittanceFacade": None, "thermalTransmittanceWindow": None,
              "thermalTransmittanceRoof": None, "thermalTransmittanceFloor": None,
              "roofShape": "sloped|sloped", "cardinalDirection": "-90|90", "roofInclination": "35|35",
              "surfaceAreaSuitableForSolarPV": "42.0|38.5"}


def validate(*rows, drop=()):
    scenario = pd.DataFrame([{**COMPAS_ROW, "id": i, **row} for i, row in enumerate(rows)]).drop(columns=list(drop))
    return validate_scenario(scenario, CONFIG.buildings_short, CONFIG.retrofit_short,
                             CONFIG.construction_type_short, scenario_name="compas.csv")


def warning_messages(*rows):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        validate(*rows)
    return [str(w.message) for w in caught if issubclass(w.category, UserWarning)]


# --- f_PV ---

def test_compas_row_is_valid_without_warnings():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert validate({}) == []


@pytest.mark.parametrize("row, allowed", [({"f_PV": 1.2}, "0 <= f_PV <= 1"), ({"f_PV": None}, "must not be empty")])
def test_invalid_f_pv(row, allowed):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with pytest.raises(ValueError, match="column 'f_PV'") as context:
            validate(row)
    assert allowed in str(context.value)


def test_without_f_pv_the_roof_sides_are_required():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with pytest.raises(ValueError, match=r"Missing columns \['f_PV1', 'f_PV2'\]"):
            validate({}, drop=["f_PV"])


def test_f_pv_and_f_stc_above_roof_only_warn():
    messages = warning_messages({"f_PV": 0.8, "f_STC": 0.4})
    assert len(messages) == 1
    assert "f_PV + f_STC = 1.2 > 1" in messages[0]


# --- roof segments ---

@pytest.mark.parametrize("value, expected", [("42.0|38.5", ["42.0", "38.5"]), (42.0, ["42.0"]), (math.nan, []),
                                             (None, []), ("", []), (" 1 | 2 |", ["1", "2"])])
def test_split_segments(value, expected):
    assert split_segments(value) == expected


def test_roof_segments_read():
    segments, problem = roof_segments(COMPAS_ROW)
    assert problem is None
    assert segments == {"areas": [42.0, 38.5], "betas": [35.0, 35.0], "gammas": [-90.0, 90.0],
                        "shapes": ["sloped", "sloped"]}


def test_no_roof_data_is_no_problem():
    row = {**COMPAS_ROW, "roofShape": "", "cardinalDirection": "", "roofInclination": "",
           "surfaceAreaSuitableForSolarPV": ""}
    assert roof_segments(row) == (None, None)
    assert roof_segments({"id": 1}) == (None, None)


@pytest.mark.parametrize("row, problem", [
    ({"roofInclination": "35"}, "differ in length"),
    ({"cardinalDirection": "south|north"}, "not a list of numbers"),
    ({"surfaceAreaSuitableForSolarPV": "0.0|0.0"}, "no roof segment with a PV area > 0"),
])
def test_unusable_roof_segments_warn_once(row, problem):
    segments, found = roof_segments({**COMPAS_ROW, **row})
    assert segments is None and problem in found
    messages = warning_messages(row, row)
    assert len(messages) == 1
    assert "Roof segments of 2 building(s) cannot be used" in messages[0]
    assert problem in messages[0]


# --- geometry from the gmlId ---

def test_switch_is_off_by_default():
    assert Scenario().geometry_seed_from_gml_id is False


def test_gml_id_seed_matches_former_compas_branch():
    expected = int.from_bytes(hashlib.sha256("DENW_0001".encode("utf-8")).digest()[:8], "little")
    assert gml_id_seed({"gmlId": "DENW_0001"}) == expected


@pytest.mark.parametrize("features", [{}, {"gmlId": None}, {"gmlId": math.nan}, {"gmlId": " "}])
def test_gml_id_seed_without_gml_id(features):
    assert gml_id_seed(features) is None


def data(random_seed=None, from_gml_id=False):
    return types.SimpleNamespace(random_seed=random_seed, geometry_seed_from_gml_id=from_gml_id)


def draws(source, n=5):
    return [source.randint(0, 10 ** 6) for _ in range(n)]


def test_geometry_from_gml_id_ignores_id_and_random_seed():
    first = geometry_random(data(random_seed=1, from_gml_id=True), {"id": 0, "gmlId": "DENW_0001"})
    second = geometry_random(data(random_seed=2, from_gml_id=True), {"id": 5, "gmlId": "DENW_0001"})
    assert draws(first) == draws(second) == draws(random.Random(gml_id_seed({"gmlId": "DENW_0001"})))


def test_geometry_without_switch_uses_random_seed():
    features = {"id": 3, "gmlId": "DENW_0001"}
    source = geometry_random(data(random_seed=42), features)
    assert draws(source) == draws(random.Random(building_seed(42, features, "geometry")))


def test_geometry_with_switch_but_without_gml_id_uses_random_seed():
    features = {"id": 3}
    source = geometry_random(data(random_seed=42, from_gml_id=True), features)
    assert draws(source) == draws(random.Random(building_seed(42, features, "geometry")))


def test_geometry_without_any_seed_uses_global_random():
    assert geometry_random(data(), {"id": 3}) is random
    assert geometry_random(data(from_gml_id=True), {"id": 3}) is random
