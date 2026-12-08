# -*- coding: utf-8 -*-
"""
Tests of the legacy U-value options of the compas branch (buildings/thermal/legacy_u_values.py, aix-heat-dev):
USE_SCENARIO_U_VALUES and CALC_INSULATION_THICKNESS.
"""
import math
import types

import numpy as np
import pytest

from districtgenerator.buildings.thermal import legacy_u_values
from districtgenerator.settings.defaults import DesignBuildingConfig


def tabula_u():
    return {"opaque": {"wall": 1.2, "roof": 0.8, "floor": 0.9, "groundfloor": 0.9}, "window": 2.8}


def test_switches_are_off_by_default():
    config = DesignBuildingConfig()
    assert config.use_scenario_u_values is False
    assert config.calc_insulation_thickness is False


def test_given_u_values_replace_tabula_values():
    U = tabula_u()
    replaced = legacy_u_values.apply_scenario_u_values(
        U, {"thermalTransmittanceFacade": 0.3, "thermalTransmittanceRoof": "0.25",
            "thermalTransmittanceFloor": 0.4, "thermalTransmittanceWindow": 1.3})
    assert replaced == ["wall", "roof", "floor", "window"]
    assert U == {"opaque": {"wall": 0.3, "roof": 0.25, "floor": 0.4, "groundfloor": 0.9}, "window": 1.3}


def test_7r2c_floor_is_groundfloor():
    U = tabula_u()
    legacy_u_values.apply_scenario_u_values(U, {"thermalTransmittanceFloor": 0.4}, floor_key="groundfloor")
    assert U["opaque"]["groundfloor"] == 0.4 and U["opaque"]["floor"] == 0.9


@pytest.mark.parametrize("value", [None, math.nan, 0, -1, "", "high", True])
def test_missing_zero_or_invalid_values_keep_tabula(value):
    U = tabula_u()
    assert legacy_u_values.apply_scenario_u_values(U, {"thermalTransmittanceFacade": value}) == []
    assert U == tabula_u()


def test_insulation_thickness():
    # wall: R_total = 0.13 + 0.3 / 0.6 + 0.04 = 0.67 m²K/W; target U 0.25 -> R 4.0 -> (4.0 - 0.67) * 0.04 = 0.1332 m
    # roof: already better than the target -> 0; floor: (1 / 1.4 - 0.5) * 0.04 < 3 cm -> 0
    envelope = types.SimpleNamespace(
        d={"opaque": {"wall": np.array([0.3]), "roof": np.array([0.4]), "floor": np.array([0.2])}},
        Lambda={"opaque": {"wall": np.array([0.6]), "roof": np.array([0.04]), "floor": np.array([0.5])}},
        R_si={"opaque": {"wall": 0.13, "roof": 0.10, "floor": 0.17}},
        R_se={"opaque": {"wall": 0.04, "roof": 0.04, "floor": 0.0}},
        U={"opaque": {"wall": 0.25, "roof": 0.5, "floor": 1.4}})
    thickness = legacy_u_values.insulation_thickness(envelope)
    assert thickness == pytest.approx([0.1332, 0.0, 0.0])
