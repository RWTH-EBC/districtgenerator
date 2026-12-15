# -*- coding: utf-8 -*-
"""
Tests of the scenario file validation (buildings/scenario_validation.py).

Invalid values must stop the run with a message naming building, column, value and allowed values.
Implausible but valid values only raise a warning. All shipped example scenarios must pass.
"""
import glob
import os
import tempfile
import unittest
import warnings

import pandas as pd

from districtgenerator.buildings.scenario_validation import validate_scenario
from districtgenerator.settings.defaults import DesignBuildingConfig
from districtgenerator.utilities.paths import SCENARIOS_DIR

CONFIG = DesignBuildingConfig()

VALID_ROW = {"id": 0, "building": "SFH", "year": 1970, "retrofit": 0, "construction_type": 2, "night_setback": 0,
             "area": 140, "heater": "HP", "dhw_heater": None, "cooling": 0, "cooler": None, "EV": 0, "f_TES": 35,
             "f_BAT": 1, "f_PV1": 0.2, "f_PV2": 0.2, "f_STC": 0, "gamma_PV": 0, "ev_charging": "on_demand"}


def validate(*rows):
    """Validate a scenario built from VALID_ROW updated with the given rows."""
    scenario = pd.DataFrame([{**VALID_ROW, "id": i, **row} for i, row in enumerate(rows)])
    return validate_scenario(scenario, CONFIG.buildings_short, CONFIG.retrofit_short,
                             CONFIG.construction_type_short, scenario_name="test.csv")


class TestScenarioValidation(unittest.TestCase):

    def assert_valid(self, **row):
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            self.assertEqual(validate(row), [])

    def assert_invalid(self, column, **row):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with self.assertRaises(ValueError) as context:
                validate(row)
        message = str(context.exception)
        self.assertIn("Invalid scenario file 'test.csv' (1 error)", message)
        self.assertIn(f"Building 0, column '{column}'", message)
        self.assertIn("allowed:", message)
        return message

    def test_valid_values(self):
        for row in ({"building": "MFH+RETAIL"}, {"building": "OB"}, {"heater": "DH"}, {"heater": "heat_grid"},
                    {"heater": "opt"}, {"heater": "opt:[HP,BOI]"}, {"heater": "HP,BOI"},
                    {"dhw_heater": "EH_DHW"}, {"cooling": 1, "cooler": "cooling_grid"},
                    {"ev_charging": "bi_directional"}, {"ev_charging": "intelligent"},
                    {"EV": 1, "f_PV1": 0.5, "f_PV2": 0.5, "f_STC" : 0}, {"year": 1860}, {"retrofit": 2},
                    {"f_PV1": 0.4, "f_PV2": 0.3, "f_STC": 0.3}):
            with self.subTest(row=row):
                self.assert_valid(**row)

    def test_invalid_values(self):
        cases = [
            ("building", {"building": "SFHH"}, "'SFHH'"),
            ("building", {"building": "OB+GS"}, "residential part"),
            ("building", {"building": "MFH+RE+GS"}, "'MFH+RE+GS'"),
            ("year", {"year": 1850}, "year >= 1860"),
            ("year", {"year": 1970.5}, "whole year"),
            ("retrofit", {"retrofit": 3}, "[0, 1, 2]"),
            ("construction_type", {"construction_type": 5}, "[0, 1, 2]"),
            ("night_setback", {"night_setback": 2}, "[0, 1]"),
            ("cooling", {"cooling": "yes"}, "[0, 1]"),
            ("area", {"area": 0}, "area > 0"),
            ("area", {"area": "big"}, "area > 0"),
            ("heater", {"heater": "HPP"}, "'DH', 'heat_grid'"),
            ("heater", {"heater": "opt:[HP,FOO]"}, "candidate list"),
            ("heater", {"heater": "[HP,BOI"}, "candidate list"),
            ("dhw_heater", {"dhw_heater": "HP"}, "EH_DHW"),
            ("cooler", {"cooling": 1, "cooler": "XY"}, "'cooling_grid'"),
            ("EV", {"EV": 1.5}, "0 <= EV <= 1"),
            ("f_TES", {"f_TES": -1}, "f_TES >= 0"),
            ("f_BAT", {"f_BAT": -1}, "f_BAT >= 0"),
            ("f_PV1", {"f_PV1": 1.2, "f_PV2": 0}, "0 <= f_PV1 <= 1"),
            ("f_STC", {"f_STC": 2}, "0 <= f_STC <= 1"),
            ("f_PV1 + f_PV2", {"f_PV1": 0.6, "f_PV2": 0.6}, "f_PV1 + f_PV2 <= 1"),
            ("f_PV1 + f_PV2 + f_STC", {"f_PV1": 0.4, "f_PV2": 0.4, "f_STC": 0.4}, "f_PV1 + f_PV2 + f_STC <= 1"),
            ("gamma_PV", {"gamma_PV": "south"}, "azimuth"),
            ("ev_charging", {"ev_charging": "smart"}, "['on_demand', 'bi_directional', 'intelligent']"),
            ("area", {"area": None}, "must not be empty"),
        ]
        for column, row, allowed in cases:
            with self.subTest(column=column, row=row):
                self.assertIn(allowed, self.assert_invalid(column, **row))

    def test_all_errors_reported_together(self):
        with self.assertRaises(ValueError) as context:
            validate({"building": "XYZ"}, {"retrofit": 7, "EV": 2})
        message = str(context.exception)
        self.assertIn("(3 errors)", message)
        self.assertIn("Building 0, column 'building'", message)
        self.assertIn("Building 1, column 'retrofit'", message)
        self.assertIn("Building 1, column 'EV'", message)

    def test_missing_column_and_duplicate_id(self):
        scenario = pd.DataFrame([VALID_ROW, VALID_ROW]).drop(columns="ev_charging")
        with self.assertRaises(ValueError) as context:
            validate_scenario(scenario, CONFIG.buildings_short, CONFIG.retrofit_short, CONFIG.construction_type_short)
        message = str(context.exception)
        self.assertIn("Missing columns ['ev_charging']", message)
        self.assertIn("duplicate ids [0]", message)

    def warning_messages(self, row):
        """Validate one row and return the messages of all UserWarnings."""
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            validate(row)
        return [str(w.message) for w in caught if issubclass(w.category, UserWarning)]

    def test_implausible_values_only_warn(self):
        for column, value in (("year", 2100), ("area", 10), ("area", 200000), ("f_TES", 500), ("f_BAT", 10),
                              ("gamma_PV", 200)):
            with self.subTest(column=column, value=value):
                messages = self.warning_messages({column: value})
                self.assertEqual(len(messages), 1)
                self.assertIn(f"column '{column}'", messages[0])
                self.assertIn("plausible range", messages[0])

    def test_unknown_column_warns(self):
        messages = self.warning_messages({"coolr": "CC"})
        self.assertEqual(len(messages), 1)
        self.assertIn("Unknown columns ['coolr']", messages[0])


class TestLoadScenario(unittest.TestCase):

    def test_example_scenarios_are_valid(self):
        from districtgenerator.buildings.district import load_scenario
        files = sorted(glob.glob(os.path.join(SCENARIOS_DIR, "example_*.csv")))
        self.assertTrue(files)
        for file in files:
            name = os.path.splitext(os.path.basename(file))[0]
            with self.subTest(scenario=name), warnings.catch_warnings():
                warnings.simplefilter("error")
                load_scenario(SCENARIOS_DIR, name)

    def test_spaces_around_delimiters_are_ignored(self):
        from districtgenerator.buildings.district import load_scenario
        header = list(VALID_ROW) + ["position", "retrofit_wall"]
        rows = [["0", "SFH", "1970", "0", "2", "0", "140", "HP", "", "0", "", "0", "35", "1", "0.2", "0.2", "0",
                 "0", "on_demand", "(12.3, 45.6)", "1"],
                ["1", "MFH+RETAIL", "1980", "0", "2", "0", "600", "BOI", "EH_DHW", "0", "", "0", "35", "0", "0.2",
                 "0.2", "0", "0", "on_demand", "(1.0, 2.0)", ""]]
        with tempfile.TemporaryDirectory() as folder:
            with open(os.path.join(folder, "clean.csv"), "w", encoding="utf-8") as file:
                file.write("\n".join(";".join(row) for row in [header] + rows) + "\n")
            # Columns aligned with spaces and tabs, Excel BOM
            with open(os.path.join(folder, "padded.csv"), "w", encoding="utf-8-sig") as file:
                file.write("\n".join(" " + " ;\t ".join(f"{v:<12}" for v in row) + "  "
                                     for row in [header] + rows) + "\n")
            clean = load_scenario(folder, "clean")
            padded = load_scenario(folder, "padded")
        pd.testing.assert_frame_equal(padded, clean)
        self.assertEqual(clean.loc[0, "position"], (12.3, 45.6))
        self.assertEqual(clean.loc[1, "building"], "MFH+RETAIL")

    def test_invalid_file_stops_with_message(self):
        from districtgenerator.buildings.district import load_scenario
        with tempfile.TemporaryDirectory() as folder:
            pd.DataFrame([{**VALID_ROW, "retrofit": 3, "dhw_heater": 1}]).to_csv(
                os.path.join(folder, "bad.csv"), sep=";", index=False)
            with self.assertRaises(ValueError) as context:
                load_scenario(folder, "bad")
        self.assertIn("Invalid scenario file 'bad.csv' (1 error)", str(context.exception))
        self.assertIn("Building 0, column 'retrofit': got 3, allowed: [0, 1, 2]", str(context.exception))


if __name__ == "__main__":
    unittest.main()
