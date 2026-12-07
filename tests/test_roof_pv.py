# -*- coding: utf-8 -*-
"""
Tests of PV on the roof segments of the scenario (PV_ROOF_SEGMENTS, energy_systems/roof_pv.py, aix-heat-dev)
and of the column f_PV of compas scenarios.
"""
import types

import numpy as np
import pandas as pd
import pytest

from districtgenerator.buildings.district import load_scenario
from districtgenerator.energy_systems import roof_pv, technologies
from districtgenerator.settings.defaults import Scenario
from test_compas_columns import COMPAS_ROW

STEPS = 24
TIME = {"timeSteps": STEPS, "timeResolution": 3600}
SITE = {"T_e": np.linspace(-5, 25, STEPS), "SunDirect": None, "SunDiffuse": None, "timeZone": 1,
        "location": (50.8, 6.1), "altitude": 200, "albedo": 0.2}
DEVICES = {
    "PV": {"area_real": 1.6, "eta_el_ref": 0.199, "gamma": 0.003, "t_cell_ref": 25, "t_cell_noct": 44,
           "G_noct": 800, "kappa_inverter": 0.02, "kappa_wiring": 0.015, "kappa_connections": 0.005,
           "kappa_soiling": 0.02, "kappa_shading": 0.03, "kappa_mismatch": 0.02, "kappa_NPR": 0.01,
           "kappa_av": 0.025, "kappa_LID": 0.015},
    "STC": {"T_flow": 50, "zero_loss": 0.786, "first_order": 0.003345, "second_order": 0.0000142},
}


class FakeSun:
    """Irradiance depending on tilt and azimuth, so that the segments give different profiles."""

    def __init__(self):
        self.calls = []

    def getSolarGains(self, beta, gamma, **kwargs):
        self.calls.append((beta[0], gamma[0]))
        profile = np.linspace(0, 800, STEPS) * (1 + beta[0] / 100) * (1 + abs(gamma[0]) / 1000)
        return np.array([profile])


def building(**features):
    envelope = types.SimpleNamespace(A={"opaque": {"roof": 100.0}})
    return {"unique_name": "0_MFH", "envelope": envelope, "buildingFeatures": {**COMPAS_ROW, **features}}


# --- segments and modules ---

def test_switch_is_off_by_default():
    assert Scenario().pv_roof_segments is False


def test_disabled_uses_standard_pv():
    b = building()
    assert not roof_pv.prepare_roof_pv(b, DEVICES, enabled=False)
    assert roof_pv.ROOF_PV_KEY not in b
    assert roof_pv.roof_pv_area(b) is None and roof_pv.roof_pv_modules(b) is None


def test_whole_modules_per_segment():
    b = building(surfaceAreaSuitableForSolarPV="42.0|38.5|1.0", roofInclination="35|0|20",
                 cardinalDirection="-90|90|0", roofShape="sloped|flat|sloped")
    assert roof_pv.prepare_roof_pv(b, DEVICES, enabled=True)
    segments = b[roof_pv.ROOF_PV_KEY]
    assert segments["modules"] == [26, 24, 0]  # 42.0 / 1.6 = 26.25, 38.5 / 1.6 = 24.06, 1.0 / 1.6 < 1
    assert segments["areas"] == pytest.approx([41.6, 38.4, 0.0])
    assert segments["betas"] == [35.0, roof_pv.FLAT_ROOF_TILT, 20.0]  # flat roof: mounted modules
    assert roof_pv.roof_pv_modules(b) == 50
    assert roof_pv.roof_pv_area(b) == pytest.approx(80.0)


@pytest.mark.parametrize("features", [
    {"roofInclination": "35"},  # lists differ in length
    {"surfaceAreaSuitableForSolarPV": "0|0"},  # no area
    {"roofShape": "", "cardinalDirection": "", "roofInclination": "", "surfaceAreaSuitableForSolarPV": ""},
])
def test_unusable_segments_use_standard_pv(features):
    b = building(**features)
    assert not roof_pv.prepare_roof_pv(b, DEVICES, enabled=True)
    assert roof_pv.ROOF_PV_KEY not in b


def test_prepare_again_removes_old_segments():
    b = building()
    roof_pv.prepare_roof_pv(b, DEVICES, enabled=True)
    roof_pv.prepare_roof_pv(b, DEVICES, enabled=False)
    assert roof_pv.ROOF_PV_KEY not in b


# --- generation ---

def test_generation_is_sum_of_segments_and_stc_as_in_develop():
    b = building(surfaceAreaSuitableForSolarPV="42.0|38.5", roofInclination="35|0", cardinalDirection="-90|90")
    roof_pv.prepare_roof_pv(b, DEVICES, enabled=True)
    pv, stc = roof_pv.calc_roof_pv_and_stc_profile(FakeSun(), TIME, SITE, DEVICES, b)

    expected_pv = sum(technologies.calc_pv_and_stc_profile(FakeSun(), TIME, SITE, DEVICES, area_roof=area,
                                                           beta=[beta], gamma=[gamma], usageFactorPV1=1.0,
                                                           usageFactorPV2=0, usageFactorSTC=0)[0]
                      for area, beta, gamma in ((41.6, 35, -90), (38.4, 35, 90)))
    _, expected_stc = technologies.calc_pv_and_stc_profile(FakeSun(), TIME, SITE, DEVICES, area_roof=100.0,
                                                           beta=[35], gamma=[0.0], usageFactorPV1=0,
                                                           usageFactorPV2=0, usageFactorSTC=0.3)
    np.testing.assert_allclose(pv, expected_pv)
    np.testing.assert_allclose(stc, expected_stc)
    assert pv.max() > 0 and stc.max() > 0


def test_generation_uses_tilt_and_azimuth_of_each_segment():
    b = building(surfaceAreaSuitableForSolarPV="42.0|38.5", roofInclination="30|0", cardinalDirection="-90|90")
    roof_pv.prepare_roof_pv(b, DEVICES, enabled=True)
    sun = FakeSun()
    roof_pv.calc_roof_pv_and_stc_profile(sun, TIME, SITE, DEVICES, b)
    # Each call of calc_pv_and_stc_profile asks for side 1 first; the last call is the STC on the TABULA roof
    assert (30.0, -90.0) in sun.calls and (35, 90.0) in sun.calls and (35, 0.0) in sun.calls


# --- f_PV in compas scenarios ---

def test_f_pv_becomes_side_one(tmp_path):
    pd.DataFrame([COMPAS_ROW, {**COMPAS_ROW, "id": 1, "f_PV": 0.8, "f_STC": 0.1}]).to_csv(
        tmp_path / "compas.csv", sep=";", index=False)
    scenario = load_scenario(str(tmp_path), "compas")
    assert scenario["f_PV1"].tolist() == [0.5, 0.8]
    assert scenario["f_PV2"].tolist() == [0.0, 0.0]


def test_develop_scenario_keeps_its_pv_columns(tmp_path):
    row = {key: value for key, value in COMPAS_ROW.items() if key != "f_PV"}
    pd.DataFrame([{**row, "f_PV1": 0.3, "f_PV2": 0.2}]).to_csv(tmp_path / "develop.csv", sep=";", index=False)
    scenario = load_scenario(str(tmp_path), "develop")
    assert scenario["f_PV1"].tolist() == [0.3]
    assert scenario["f_PV2"].tolist() == [0.2]
