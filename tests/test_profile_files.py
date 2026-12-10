# -*- coding: utf-8 -*-
"""
Tests for the options of the profile files: names (PROFILE_NAMES), compression (COMPRESS_PROFILES),
optional minutely DHW profile (SAVE_MINUTELY_PROFILES), ids in the static file and the DHW design (DHW_DESIGN).
"""
import os
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from districtgenerator.file_io import profile_store

TIME_CFG = {"timeResolution": 3600, "dataLength": 8760 * 3600}
N_HOURS = 8760


def hourly(seed):
    """Reproducible hourly test profile with more than 3 decimals."""
    return np.random.default_rng(seed).random(N_HOURS) * 1000


def save(path, name="0_SFH", compress=False, save_minutely=True, features=None, dhw_minutely="random"):
    """Save a complete set of test profiles and return the hourly electricity profile."""
    elec = hourly(1)
    minutely = np.random.default_rng(2).random(N_HOURS * 60) if dhw_minutely == "random" else dhw_minutely
    profile_store.save_profiles(name=name, elec=elec, dhw=hourly(3), dhw_minutely=minutely, occ=hourly(4),
                                gains=hourly(5), EV_carcharging_ondemand=hourly(6), EV_carprofile=hourly(7),
                                ev_capacity=[0], ice_carprofile=hourly(8), nb_units=1, nb_occ=[2],
                                heatload=1000.0, bivalent=500.0, heatlimit=300.0, path=str(path),
                                time_cfg=TIME_CFG, compress=compress, save_minutely=save_minutely,
                                building_features=features)
    profile_store.save_heating_profile(heat=hourly(9), cooling=hourly(10), name=name, path=str(path),
                                       compress=compress)
    return elec


# --- Names --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("names, suffix, expected", [
    ("scenario", None, "zone_A_0_TH"),
    ("short", None, "0_TH"),
    ("scenario", "Main", "zone_A_0_TH_Main"),
    ("short", "Secondary", "0_TH_Secondary"),
])
def test_building_name(names, suffix, expected):
    assert profile_store.building_name("zone_A", 0, "TH", names, suffix=suffix) == expected


def test_building_name_default_is_develop_naming():
    assert profile_store.building_name("zone_A", 12, "MFH+OB") == "zone_A_12_MFH+OB"


@pytest.mark.parametrize("names, compress, expected", [
    ("scenario", False, "decentralPV_0_TH.csv"),
    ("scenario", True, "decentralPV_0_TH.csv.gz"),
    ("short", False, "0_TH_generationPV.csv"),
    ("short", True, "0_TH_generationPV.csv.gz"),
])
def test_generation_file_name(names, compress, expected):
    assert profile_store.generation_file_name("0_TH", "PV", names, compress) == expected


def test_unknown_profile_names_raise():
    with pytest.raises(ValueError, match="profile_names"):
        profile_store.building_name("zone_A", 0, "TH", "long")
    with pytest.raises(ValueError, match="profile_names"):
        profile_store.generation_file_name("0_TH", "PV", "long")


# --- Saving and loading -------------------------------------------------------------------------------------------

def test_default_files_and_rounding(tmp_path):
    elec = save(tmp_path)

    assert sorted(os.listdir(tmp_path)) == ["0_SFH_static.csv", "0_SFH_timeseries.csv",
                                            "0_SFH_timeseries_minutely.csv"]
    loaded = profile_store.load_profiles("0_SFH", str(tmp_path), TIME_CFG)
    # Time series are rounded to 3 decimals
    np.testing.assert_array_equal(loaded[0], elec.round(3))
    assert len(loaded[2]) == N_HOURS * 60


def test_compressed_files_are_loaded(tmp_path):
    elec = save(tmp_path, compress=True)

    assert sorted(os.listdir(tmp_path)) == ["0_SFH_static.csv", "0_SFH_timeseries.csv.gz",
                                            "0_SFH_timeseries_minutely.csv.gz"]
    loaded = profile_store.load_profiles("0_SFH", str(tmp_path), TIME_CFG)
    np.testing.assert_array_equal(loaded[0], elec.round(3))
    heat, cooling = profile_store.load_heating_profiles("0_SFH", str(tmp_path))
    np.testing.assert_array_equal(heat, hourly(9).round(3))


def test_writing_other_format_removes_old_file(tmp_path):
    save(tmp_path, compress=False)
    save(tmp_path, compress=True)

    assert not (tmp_path / "0_SFH_timeseries.csv").exists()
    assert (tmp_path / "0_SFH_timeseries.csv.gz").exists()


def test_compressed_file_is_preferred(tmp_path):
    save(tmp_path, compress=False)
    # A compressed file with other values next to the plain one, e.g. from an older run
    df = pd.read_csv(tmp_path / "0_SFH_timeseries.csv", sep=";")
    df["elec"] = 1.0
    df.to_csv(tmp_path / "0_SFH_timeseries.csv.gz", sep=";", index=False)

    loaded = profile_store.load_profiles("0_SFH", str(tmp_path), TIME_CFG)
    np.testing.assert_array_equal(loaded[0], np.ones(N_HOURS))


def test_without_minutely_profile(tmp_path):
    save(tmp_path, save_minutely=False)

    assert not (tmp_path / "0_SFH_timeseries_minutely.csv").exists()
    assert profile_store.load_profiles("0_SFH", str(tmp_path), TIME_CFG)[2] is None


def test_missing_minutely_profile_is_not_saved(tmp_path):
    # Profiles loaded without minutely profile can be saved again
    save(tmp_path, dhw_minutely=None)

    assert not (tmp_path / "0_SFH_timeseries_minutely.csv").exists()


def test_missing_timeseries_raises(tmp_path):
    with pytest.raises(FileNotFoundError, match="Timeseries file not found"):
        profile_store.load_profiles("0_SFH", str(tmp_path), TIME_CFG)


@pytest.mark.parametrize("features, expected", [
    ({"gmlId": "DENW_123"}, "DENW_123"),
    (pd.Series({"gmlId": "DENW_456", "area": 100}), "DENW_456"),
])
def test_gml_id_in_static_file(tmp_path, features, expected):
    save(tmp_path, features=features)

    static = pd.read_csv(tmp_path / "0_SFH_static.csv", sep=";")
    assert static["gmlId"].iloc[0] == expected


@pytest.mark.parametrize("features", [None, {"area": 100}, {"gmlId": np.nan}])
def test_no_gml_id_column_without_value(tmp_path, features):
    save(tmp_path, features=features)

    assert "gmlId" not in pd.read_csv(tmp_path / "0_SFH_static.csv", sep=";").columns


@pytest.mark.parametrize("names, compress", [("scenario", False), ("short", True)])
def test_generation_profile(tmp_path, names, compress):
    values = np.arange(5) * 1.234

    written = profile_store.save_generation_profile(values, str(tmp_path / "gen"), "0_TH", "STC", names, compress)

    assert os.path.basename(written) == profile_store.generation_file_name("0_TH", "STC", names, compress)
    np.testing.assert_allclose(np.loadtxt(written), values.round(2))


# --- DHW design ---------------------------------------------------------------------------------------------------

def design_dhw(dhw_design, dhw_minutely):
    """Design the energy system of a stub building and return its DHW design load."""
    from districtgenerator.energy_systems.building_energy_system import BES

    building = {
        "unique_name": "0_SFH",
        "buildingFeatures": {"heater": "HP", "dhw_heater": None},
        "envelope": SimpleNamespace(heatload=10000.0, heatlimit=2000.0, coolingload=0.0, dhwpower=3000.0),
        "user": SimpleNamespace(dhw_minutely=dhw_minutely, building="SFH", nb_flats=1),
    }
    design_data = {"T_bivalent": -2.0, "T_heatlimit": 15.0, "dhw_design": dhw_design}
    bes = BES(physics={}, decentral_device_data={}, design_building_data=design_data)
    # Only the DHW design load is checked: the sizing of the devices afterwards needs more data than the stub has
    try:
        bes.designECS(building, {"T_ne": -12.0})
    except (KeyError, TypeError, AttributeError):
        pass
    return bes.design_load_dhw


def test_dhw_design_envelope_uses_dhwpower():
    assert design_dhw("envelope", None) == 3000.0


def test_dhw_design_minutely_uses_moving_average():
    minutely = np.zeros(N_HOURS * 60)
    minutely[1000:1030] = 6000.0  # 30 minutes at 6 kW -> 3 kW as 60-minute average
    assert design_dhw("minutely", minutely) == pytest.approx(3000.0)


def test_dhw_design_minutely_without_profile_raises():
    with pytest.raises(ValueError, match="DHW_DESIGN=envelope"):
        design_dhw("minutely", None)


# --- Settings -----------------------------------------------------------------------------------------------------

def test_settings_defaults_keep_develop_behaviour():
    from districtgenerator.settings.defaults import DesignBuildingConfig, Scenario

    scenario = Scenario(_env_file=None)
    assert (scenario.profile_names, scenario.compress_profiles, scenario.save_minutely_profiles) == \
           ("scenario", False, True)
    assert DesignBuildingConfig(_env_file=None).dhw_design == "minutely"


def test_settings_read_from_env(monkeypatch):
    from districtgenerator.settings.defaults import DesignBuildingConfig, Scenario

    monkeypatch.setenv("PROFILE_NAMES", "short")
    monkeypatch.setenv("COMPRESS_PROFILES", "True")
    monkeypatch.setenv("SAVE_MINUTELY_PROFILES", "False")
    monkeypatch.setenv("DHW_DESIGN", "envelope")

    scenario = Scenario(_env_file=None)
    assert (scenario.profile_names, scenario.compress_profiles, scenario.save_minutely_profiles) == \
           ("short", True, False)
    assert DesignBuildingConfig(_env_file=None).dhw_design == "envelope"
