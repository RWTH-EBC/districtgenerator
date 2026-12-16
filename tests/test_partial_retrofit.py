# -*- coding: utf-8 -*-
"""
Tests of the retrofit levels per envelope component (partial retrofit of residential buildings).

Covers the assignment of the levels (buildings/typology/retrofit_components.py), the component-wise TABULA
constructions of the 5R1C and 7R2C envelopes and the checks of the scenario validation.
"""
import random
import unittest
import warnings
from collections import Counter

import numpy as np
import pandas as pd
from teaser.project import Project

from districtgenerator.buildings import thermal
from districtgenerator.buildings.scenario_validation import validate_scenario
from districtgenerator.buildings.typology import retrofit_components as rc
from districtgenerator.settings.defaults import DesignBuildingConfig, PhysicsConfig

CONFIG = DesignBuildingConfig()
BLDGS = CONFIG.__dict__

VALID_ROW = {"id": 0, "building": "SFH", "year": 1970, "retrofit": 0, "construction_type": 2, "night_setback": 0,
             "area": 140, "heater": "HP", "dhw_heater": None, "cooling": 0, "cooler": None, "EV": 0, "f_TES": 35,
             "f_BAT": 1, "f_PV1": 0.2, "f_PV2": 0.2, "f_STC": 0, "gamma_PV": 0, "ev_charging": "on_demand"}


class NoRandom:
    """Random source that fails when it is used."""

    def choices(self, *args, **kwargs):
        raise AssertionError("The random source must not be used without partial retrofit.")


class TestComponentLevels(unittest.TestCase):
    """Retrofit level per component from the scenario row."""

    def test_construction_data_of_level(self):
        self.assertEqual(rc.construction_data_of_level(0, BLDGS), "tabula_de_standard")
        self.assertEqual(rc.construction_data_of_level(1, BLDGS), "tabula_de_retrofit")
        self.assertEqual(rc.construction_data_of_level(2, BLDGS), "tabula_de_adv_retrofit")

    def test_without_component_columns_all_components_get_building_level(self):
        for level in (0, 1, 2):
            with self.subTest(retrofit=level):
                levels = rc.resolve_component_levels(pd.Series({"id": 0, "retrofit": level}), NoRandom())
                self.assertEqual(levels, {component: level for component in rc.COMPONENTS})

    def test_component_columns_override_building_level(self):
        features = pd.Series({"id": 0, "retrofit": 0, "retrofit_wall": 1.0, "retrofit_window": np.nan,
                              "retrofit_roof": 2, "retrofit_floor": "", "partial_retrofit": 0})
        levels = rc.resolve_component_levels(features, NoRandom())
        self.assertEqual(levels, {"wall": 1, "window": 0, "roof": 2, "floor": 0})

    def test_partial_retrofit_draws_one_to_three_components(self):
        rng = random.Random(0)
        for _ in range(500):
            levels = rc.resolve_component_levels(pd.Series({"id": 0, "retrofit": 0, "partial_retrofit": 1}), rng)
            retrofitted = [c for c, level in levels.items() if level == rc.PARTIAL_LEVEL]
            self.assertIn(len(retrofitted), (1, 2, 3))
            self.assertTrue(all(level in (0, rc.PARTIAL_LEVEL) for level in levels.values()))

    def test_partial_retrofit_is_reproducible_with_seed(self):
        draws = [[rc.draw_partial_components(random.Random(seed)) for seed in range(50)] for _ in range(2)]
        self.assertEqual(draws[0], draws[1])

    def test_partial_retrofit_follows_iwu_shares(self):
        rng = random.Random(1)
        draws = [rc.draw_partial_components(rng) for _ in range(20000)]
        counts = Counter(len(draw) for draw in draws)
        for number, probability in rc.MEASURE_COUNT_PROBABILITIES.items():
            with self.subTest(number_of_measures=number):
                self.assertAlmostEqual(counts[number] / len(draws), probability, delta=0.015)

        single = Counter(draw[0] for draw in draws if len(draw) == 1)
        total = sum(single.values())
        for component, weight in rc.COMPONENT_WEIGHTS[1].items():
            with self.subTest(component=component):
                self.assertAlmostEqual(single[component] / total, weight, delta=0.02)

    def test_component_construction_data(self):
        data = rc.component_construction_data({"wall": 1, "window": 0, "roof": 2, "floor": 0}, BLDGS)
        self.assertEqual(data, {"wall": "tabula_de_retrofit", "window": "tabula_de_standard",
                                "roof": "tabula_de_adv_retrofit", "floor": "tabula_de_standard"})


class TestComponentConstructions(unittest.TestCase):
    """Envelopes use the TABULA construction of each component."""

    @classmethod
    def setUpClass(cls):
        cls.prj = Project()
        cls.prj.add_residential(name="ResidentialBuildingTabula", geometry_data="tabula_de_single_family_house",
                                construction_data="tabula_de_standard", year_of_construction=1970,
                                number_of_floors=2, height_of_floors=2.5, net_leased_area=140)
        cls.params = {"id": 0, "id_teaser": 0, "year": 1970, "retrofit": 0, "building": "SFH"}

    def envelope(self, model, construction_data, component_construction_data=None):
        Envelope = thermal.get_envelope_class(model)
        return Envelope(prj=self.prj, building_params=self.params, construction_data=construction_data,
                        physics=PhysicsConfig().__dict__, design_building_data=BLDGS,
                        component_construction_data=component_construction_data)

    def test_only_wall_retrofitted(self):
        for model, floor in (("5R1C", "floor"), ("7R2C", "groundfloor")):
            with self.subTest(model=model):
                standard = self.envelope(model, "tabula_de_standard")
                retrofit = self.envelope(model, "tabula_de_retrofit")
                partial = self.envelope(model, "tabula_de_standard", {"wall": "tabula_de_retrofit"})

                self.assertLess(retrofit.U["opaque"]["wall"], standard.U["opaque"]["wall"])
                np.testing.assert_allclose(partial.U["opaque"]["wall"], retrofit.U["opaque"]["wall"])
                for component in ("roof", floor):
                    np.testing.assert_allclose(partial.U["opaque"][component], standard.U["opaque"][component])
                np.testing.assert_allclose(partial.U["window"], standard.U["window"])

    def test_without_component_data_unchanged(self):
        for model in ("5R1C", "7R2C"):
            with self.subTest(model=model):
                default = self.envelope(model, "tabula_de_retrofit")
                explicit = self.envelope(model, "tabula_de_retrofit",
                                         {c: "tabula_de_retrofit" for c in rc.COMPONENTS})
                for component in default.U["opaque"]:
                    np.testing.assert_allclose(default.U["opaque"][component], explicit.U["opaque"][component])
                np.testing.assert_allclose(default.U["window"], explicit.U["window"])


class TestOverlappingAgeGroups(unittest.TestCase):
    """
    Envelopes choose the same TABULA element as TEASER where age groups overlap.

    In the TEASER data, the retrofitted outer walls of single family houses cover [2002, 2010] and [2010, 2015], the
    retrofitted roofs [2002, 2009] and [2009, 2015]. TEASER takes the first match; the envelopes must not append the
    layers of both matches.
    """

    CASES = [(year, construction) for year in (2009, 2010)
             for construction in ("tabula_de_retrofit", "tabula_de_adv_retrofit")]

    @staticmethod
    def teaser_layers(building, names):
        """Layer thicknesses of the first TEASER element of the building whose name is in `names`."""
        zone = building.thermal_zones[0]
        for element in zone.outer_walls + zone.rooftops:
            if element.name in names:
                return [layer.thickness for layer in element.layer]
        raise AssertionError(f"No TEASER element with a name in {list(names)}")

    def test_layers_as_teaser(self):
        for year, construction in self.CASES:
            prj = Project()
            prj.add_residential(name="ResidentialBuildingTabula", geometry_data="tabula_de_single_family_house",
                                construction_data=construction, year_of_construction=year,
                                number_of_floors=2, height_of_floors=2.5, net_leased_area=140)
            building = prj.buildings[0]
            params = {"id": 0, "id_teaser": 0, "year": year, "retrofit": 1, "building": "SFH"}
            for model in ("5R1C", "7R2C"):
                with self.subTest(year=year, construction=construction, model=model):
                    env = thermal.get_envelope_class(model)(
                        prj=prj, building_params=params, construction_data=construction,
                        physics=PhysicsConfig().__dict__, design_building_data=BLDGS)
                    np.testing.assert_allclose(env.d["opaque"]["wall"],
                                               self.teaser_layers(building, building._outer_wall_names_1))
                    np.testing.assert_allclose(env.d["opaque"]["roof"],
                                               self.teaser_layers(building, building.roof_names_1))


def validate(**row):
    """Validate a scenario with one building from VALID_ROW updated with row."""
    scenario = pd.DataFrame([{**VALID_ROW, **row}])
    return validate_scenario(scenario, CONFIG.buildings_short, CONFIG.retrofit_short,
                             CONFIG.construction_type_short, scenario_name="test.csv")


class TestValidation(unittest.TestCase):
    """Scenario validation of the component retrofit columns."""

    def test_valid(self):
        for row in ({"retrofit_wall": 1}, {"retrofit_window": 2, "retrofit_roof": 0},
                    {"partial_retrofit": 1}, {"partial_retrofit": 0, "retrofit": 1, "retrofit_floor": 2},
                    {"retrofit": 1, "retrofit_wall": 1},
                    {"retrofit": 1, "retrofit_wall": 1, "retrofit_window": 2, "retrofit_roof": 2,
                     "retrofit_floor": 2},
                    {"building": "MFH+RETAIL", "partial_retrofit": 1}, {"building": "OB", "partial_retrofit": 0}):
            with self.subTest(row=row):
                with warnings.catch_warnings():
                    warnings.simplefilter("error")
                    self.assertEqual(validate(**row), [])

    def test_invalid(self):
        cases = [
            ("retrofit_wall", {"retrofit_wall": 3}, "[0, 1, 2]"),
            ("partial_retrofit", {"partial_retrofit": 2}, "[0, 1]"),
            ("partial_retrofit", {"partial_retrofit": 1, "retrofit": 1}, "only with retrofit = 0"),
            ("retrofit_roof", {"partial_retrofit": 1, "retrofit_roof": 1}, "empty if partial_retrofit = 1"),
            ("retrofit_wall", {"building": "OB", "retrofit_wall": 1}, "only for residential buildings"),
            ("partial_retrofit", {"building": "OB", "partial_retrofit": 1}, "only for residential buildings"),
            # retrofit is the lowest level of the envelope (case A: heating curve too optimistic)
            ("retrofit_wall", {"retrofit": 2, "retrofit_wall": 0}, ">= retrofit (2)"),
            ("retrofit_floor", {"partial_retrofit": 0, "retrofit": 2, "retrofit_floor": 1}, ">= retrofit (2)"),
            # all components above retrofit (case B: heating curve too pessimistic)
            ("retrofit", {"retrofit_wall": 1, "retrofit_window": 1, "retrofit_roof": 1, "retrofit_floor": 1},
             "lowest component level (1)"),
            ("retrofit", {"retrofit_wall": 2, "retrofit_window": 1, "retrofit_roof": 2, "retrofit_floor": 1},
             "lowest component level (1)"),
        ]
        for column, row, allowed in cases:
            with self.subTest(row=row):
                with self.assertRaises(ValueError) as context:
                    validate(**row)
                message = str(context.exception)
                self.assertIn("(1 error)", message)
                self.assertIn(f"Building 0, column '{column}'", message)
                self.assertIn(allowed, message)


if __name__ == "__main__":
    unittest.main()
