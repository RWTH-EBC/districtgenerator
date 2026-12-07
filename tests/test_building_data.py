# -*- coding: utf-8 -*-
"""
Tests of the optional building data of the scenario file (buildings/building_data.py):
number_of_floors, height, nb_flats and nb_occ.

Given values are used, missing values keep the previous estimates, invalid or inconsistent values are
logged and replaced by the fallback.
"""
import logging
import math
import random as rd
import warnings

import pandas as pd
import pytest
from teaser.project import Project

from districtgenerator.buildings import building_data
from districtgenerator.buildings.profiles.users import Users
from districtgenerator.buildings.scenario_validation import validate_scenario
from districtgenerator.buildings.typology import residential
from districtgenerator.settings.defaults import DesignBuildingConfig

LOGGER = "districtgenerator.buildings.building_data"
FEATURES = {"id": 7, "building": "MFH", "year": 1970, "retrofit": 0, "area": 600}


def features(**values):
    return pd.Series({**FEATURES, **values})


# --- number_of_floors ---

@pytest.mark.parametrize("value, expected", [(3, 3), (3.0, 3), ("4", 4), (1, 1)])
def test_number_of_floors_given(value, expected):
    assert building_data.number_of_floors(features(number_of_floors=value)) == expected


@pytest.mark.parametrize("value", [None, math.nan, ""])
def test_number_of_floors_missing(value, caplog):
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert building_data.number_of_floors(features(number_of_floors=value)) is None
    assert not caplog.records


def test_number_of_floors_column_missing():
    assert building_data.number_of_floors(features()) is None


@pytest.mark.parametrize("value", [0, -2, 2.5, "two", True])
def test_number_of_floors_invalid_is_logged(value, caplog):
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert building_data.number_of_floors(features(number_of_floors=value)) is None
    assert "Building 7 (MFH): number_of_floors" in caplog.text
    assert "estimated" in caplog.text


# --- height ---

def test_floor_height_from_height():
    assert building_data.floor_height(features(height=9.0), 3) == pytest.approx(3.0)


@pytest.mark.parametrize("height, floors", [(20.0, 2), (4.0, 2)])
def test_floor_height_implausible_falls_back(height, floors, caplog):
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert building_data.floor_height(features(height=height), floors) is None
    assert not caplog.records  # implausible storey heights are only logged on DEBUG


@pytest.mark.parametrize("value", [None, math.nan, ""])
def test_floor_height_missing(value):
    assert building_data.floor_height(features(height=value), 3) is None


@pytest.mark.parametrize("value", [0, -5, "high"])
def test_floor_height_invalid_is_logged(value, caplog):
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert building_data.floor_height(features(height=value), 3) is None
    assert "height" in caplog.text


# --- nb_flats and nb_occ ---

@pytest.mark.parametrize("nb_flats, nb_occ, expected", [
    (2, "[2, 3]", (2, [2, 3])),
    (2.0, "[1,5]", (2, [1, 5])),
    (1, "[4]", (1, [4])),
    (1, 3, (1, [3])),
    (1, "3", (1, [3])),
    (3, None, (3, None)),
    (3, math.nan, (3, None)),
    (None, None, (None, None)),
    (math.nan, math.nan, (None, None)),
])
def test_flats_and_occupants_valid(nb_flats, nb_occ, expected, caplog):
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert building_data.flats_and_occupants(features(nb_flats=nb_flats, nb_occ=nb_occ)) == expected
    assert not caplog.records


@pytest.mark.parametrize("nb_occ, problem", [
    ("[2]", "has 1 entries for 2 flats"),
    ("[1, 2, 3]", "has 3 entries for 2 flats"),
    ("[0, 2]", "outside 1-5"),
    ("[2, 6]", "outside 1-5"),
    ("[2, x]", "cannot be read"),
    ("[2.5, 1]", "cannot be read"),
    ("many", "cannot be read"),
])
def test_occupants_not_matching_fall_back_to_two_per_flat(nb_occ, problem, caplog):
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        result = building_data.flats_and_occupants(features(nb_flats=2, nb_occ=nb_occ))
    assert result == (2, [2, 2])
    assert problem in caplog.text
    assert "using 2 occupants per flat" in caplog.text


@pytest.mark.parametrize("nb_flats", [0, -1, 1.5, "two"])
def test_invalid_number_of_flats_is_logged(nb_flats, caplog):
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert building_data.flats_and_occupants(features(nb_flats=nb_flats, nb_occ="[2]")) == (None, None)
    assert "nb_flats" in caplog.text


def test_occupants_without_flats_are_ignored(caplog):
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert building_data.flats_and_occupants(features(nb_occ="[2, 3]")) == (None, None)
    assert "nb_flats is missing" in caplog.text


# --- use in Users ---

def test_users_take_given_flats_and_occupants():
    user = Users(building="MFH", area=600, year_of_construction=1990, retrofit=0, nb_flats=3, nb_occ=[1, 4, 5])
    assert user.nb_flats == 3
    assert user.nb_occ == [1, 4, 5]
    assert len(user.annual_el_demand_per_flat) == 3


def test_users_draw_occupants_for_given_flats():
    user = Users(building="MFH", area=600, year_of_construction=1990, retrofit=0, nb_flats=4)
    assert user.nb_flats == 4
    assert len(user.nb_occ) == 4
    assert all(1 <= occ <= 5 for occ in user.nb_occ)


def test_users_without_given_values_unchanged():
    """Without the optional values Users draws exactly as before (same random state, same result)."""
    rd.seed(42)
    before = Users(building="MFH", area=600, year_of_construction=1990, retrofit=0)
    rd.seed(42)
    after = Users(building="MFH", area=600, year_of_construction=1990, retrofit=0, nb_flats=None, nb_occ=None)
    assert (before.nb_flats, before.nb_occ) == (after.nb_flats, after.nb_occ)


def test_users_reject_inconsistent_occupants():
    with pytest.raises(ValueError, match="2 entries for 3 flats"):
        Users(building="MFH", area=600, year_of_construction=1990, retrofit=0, nb_flats=3, nb_occ=[2, 2])


# --- use in the residential geometry ---

def add_building(**values):
    """Add one residential building to a new TEASER project and return the TEASER building."""
    prj = Project()
    building = {"buildingFeatures": features(**values)}
    bldgs = DesignBuildingConfig().__dict__
    residential.add_residential_building(prj, building, "multi_family_house", bldgs, rd.Random(1))
    return prj.buildings[-1]


def test_residential_geometry_uses_given_floors_and_height():
    teaser_building = add_building(number_of_floors=4, height=12.0)
    assert teaser_building.number_of_floors == 4
    assert teaser_building.height_of_floors == pytest.approx(3.0)


def test_residential_geometry_implausible_height_uses_construction_year():
    teaser_building = add_building(number_of_floors=4, height=30.0)
    assert teaser_building.number_of_floors == 4
    assert teaser_building.height_of_floors == pytest.approx(2.5)  # year 1970


def test_residential_geometry_without_given_values_unchanged():
    """Without the optional columns the floors are drawn exactly as before."""
    assert add_building().number_of_floors == add_building(number_of_floors=None, height=None).number_of_floors


# --- scenario validation ---

def test_building_data_columns_are_known():
    row = {"id": 0, "building": "MFH", "year": 1970, "retrofit": 0, "construction_type": 2, "night_setback": 0,
           "area": 600, "heater": "HP", "cooling": 0, "EV": 0, "f_TES": 35, "f_BAT": 1, "f_PV1": 0.2,
           "f_PV2": 0.2, "f_STC": 0, "gamma_PV": 0, "ev_charging": "on_demand",
           "number_of_floors": 3, "height": 9.0, "nb_flats": 2, "nb_occ": "[2, 3]"}
    config = DesignBuildingConfig()
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert validate_scenario(pd.DataFrame([row]), config.buildings_short, config.retrofit_short,
                                 config.construction_type_short) == []
