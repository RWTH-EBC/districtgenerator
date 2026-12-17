# -*- coding: utf-8 -*-
"""
Tests of the heating setpoint from the specific transmission heat loss H'T (occupant behaviour, UBA 2022).

Covers the functions in buildings/thermal/occupant_setpoint.py and their use in the 5R1C and 7R2C envelopes with
heating_setpoint_mode = "envelope", and the default "fixed" setpoint of the config.
"""
import os
import unittest
from unittest.mock import patch

import numpy as np
from pydantic import ValidationError
from teaser.project import Project

from districtgenerator.buildings import thermal
from districtgenerator.buildings.thermal import occupant_setpoint as osp
from districtgenerator.settings.defaults import DesignBuildingConfig, PhysicsConfig

FIXED = DesignBuildingConfig().__dict__
BLDGS = {**FIXED, "heating_setpoint_mode": "envelope"}
NIGHT_SETBACK_CONFIG = FIXED["T_set_min"] - FIXED["T_set_min_night"]
MODELS = (("5R1C", "wall", "floor"), ("7R2C", "walls", "groundfloor"))


class TestSpecificTransmissionLoss(unittest.TestCase):
    """H'T from areas, U-values, F_x and thermal bridge surcharge."""

    def test_area_weighted_mean_with_thermal_bridges(self):
        areas = {"wall": 100.0, "window": 20.0, "roof": 80.0, "floor": 80.0}
        u_values = {"wall": 1.0, "window": 3.0, "roof": 0.5, "floor": 1.0}
        expected = (100 * 1.0 + 20 * 3.0 + 80 * 0.5 + 0.8 * 80 * 1.0) / 280 + 0.05
        result = osp.specific_transmission_loss(areas, u_values, f_x={"floor": 0.8})
        self.assertAlmostEqual(result, expected)

    def test_defaults(self):
        areas = {"wall": 10.0, "floor": 10.0}
        u_values = {"wall": 1.0, "floor": 0.5}
        self.assertAlmostEqual(osp.specific_transmission_loss(areas, u_values), 0.75 + osp.U_THERMAL_BRIDGE)
        self.assertAlmostEqual(osp.specific_transmission_loss(areas, u_values, u_thermal_bridge=0), 0.75)

    def test_zero_area_raises(self):
        with self.assertRaises(ValueError):
            osp.specific_transmission_loss({"wall": 0.0}, {"wall": 1.0})


class TestOccupantSetpoint(unittest.TestCase):
    """Linear ramps of UBA 2022 between H'T = 1.0 and 0.3."""

    def test_limits_single_family_house(self):
        for h_t in (1.0, 1.5):
            poor = osp.occupant_setpoint(h_t, "SFH")
            self.assertAlmostEqual(poor["T_heated"], 18.0)
            self.assertAlmostEqual(poor["indirectly_heated_share"], 0.40)
            self.assertAlmostEqual(poor["T_set_min"], 0.40 * 15 + 0.60 * 18)
        for h_t in (0.3, 0.1):
            good = osp.occupant_setpoint(h_t, "SFH")
            self.assertAlmostEqual(good["T_heated"], 22.0)
            self.assertAlmostEqual(good["indirectly_heated_share"], 0.15)
            self.assertAlmostEqual(good["T_set_min"], 0.15 * 15 + 0.85 * 22)

    def test_limits_multi_family_house(self):
        for building_type in ("MFH", "AB"):
            with self.subTest(building_type=building_type):
                self.assertAlmostEqual(osp.occupant_setpoint(1.2, building_type)["indirectly_heated_share"], 0.30)
                self.assertAlmostEqual(osp.occupant_setpoint(0.2, building_type)["indirectly_heated_share"], 0.10)

    def test_linear_in_between(self):
        middle = osp.occupant_setpoint(0.65, "TH")
        self.assertAlmostEqual(middle["T_heated"], 20.0)
        self.assertAlmostEqual(middle["indirectly_heated_share"], 0.275)
        self.assertAlmostEqual(middle["T_set_min_night"], middle["T_set_min"] - 3.0)

    def test_night_setback_parameter(self):
        setpoint = osp.occupant_setpoint(0.65, "TH", night_setback=2.0)
        self.assertAlmostEqual(setpoint["T_set_min_night"], setpoint["T_set_min"] - 2.0)

    def test_setpoint_falls_with_h_t(self):
        setpoints = [osp.occupant_setpoint(h_t, "SFH")["T_set_min"] for h_t in np.linspace(0.2, 1.2, 21)]
        self.assertTrue(all(a >= b for a, b in zip(setpoints, setpoints[1:])))

    def test_non_residential_raises(self):
        with self.assertRaises(ValueError):
            osp.occupant_setpoint(0.5, "OB")


class TestSetpointMode(unittest.TestCase):
    """heating_setpoint_mode: 'fixed' by default, 'envelope' on request."""

    @classmethod
    def setUpClass(cls):
        cls.prj = Project()
        cls.prj.add_residential(name="ResidentialBuildingTabula", geometry_data="tabula_de_single_family_house",
                                construction_data="tabula_de_standard", year_of_construction=1970,
                                number_of_floors=2, height_of_floors=2.5, net_leased_area=140)

    def envelope(self, model, bldgs, construction_data="tabula_de_standard", component_construction_data=None):
        params = {"id": 0, "id_teaser": 0, "year": 1970, "retrofit": 0, "building": "SFH"}
        return thermal.get_envelope_class(model)(prj=self.prj, building_params=params,
                                                 construction_data=construction_data,
                                                 physics=PhysicsConfig().__dict__, design_building_data=bldgs,
                                                 component_construction_data=component_construction_data)

    def test_default_is_fixed(self):
        self.assertEqual(DesignBuildingConfig().heating_setpoint_mode, "fixed")

    def test_mode_from_environment_and_invalid_mode(self):
        with patch.dict(os.environ, {"HEATING_SETPOINT_MODE": "envelope"}):
            self.assertEqual(DesignBuildingConfig().heating_setpoint_mode, "envelope")
        with self.assertRaises(ValidationError):
            DesignBuildingConfig(heating_setpoint_mode="h_t")

    def test_fixed_setpoint_from_config(self):
        variants = {"standard": ("tabula_de_standard", None), "retrofit": ("tabula_de_retrofit", None),
                    "partial": ("tabula_de_standard", {"wall": "tabula_de_retrofit"})}
        for model, _, _ in MODELS:
            for name, (construction, components) in variants.items():
                with self.subTest(model=model, variant=name):
                    env = self.envelope(model, FIXED, construction, components)
                    self.assertEqual(env.T_set_min, FIXED["T_set_min"])
                    self.assertEqual(env.T_set_min_night, FIXED["T_set_min_night"])
                    self.assertFalse(hasattr(env, "partially_heated_portion"))
                    # H'T is calculated in both modes
                    self.assertGreater(env.H_T_spec, 0)

    def test_same_h_t_in_both_modes(self):
        for model, _, _ in MODELS:
            with self.subTest(model=model):
                fixed, envelope = self.envelope(model, FIXED), self.envelope(model, BLDGS)
                self.assertAlmostEqual(fixed.H_T_spec, envelope.H_T_spec)
                self.assertNotAlmostEqual(fixed.T_set_min, envelope.T_set_min)

    def test_design_temperature_not_adjusted(self):
        for model, _, _ in MODELS:
            with self.subTest(model=model):
                env = self.envelope(model, BLDGS)
                self.assertEqual(env.T_design_heating, FIXED["T_set_min"])
                self.assertLess(env.T_set_min, env.T_design_heating)

    def test_setpoint_recalculated_after_change_of_u_values(self):
        for model, _, _ in MODELS:
            with self.subTest(model=model):
                env = self.envelope(model, BLDGS)
                h_t_before, t_set_before = env.H_T_spec, env.T_set_min
                env.U["window"] = env.U["window"] * 0.5
                env.adjustSetpointToEnvelope()
                self.assertLess(env.H_T_spec, h_t_before)
                self.assertGreater(env.T_set_min, t_set_before)

    def test_night_setback_from_config_in_both_modes(self):
        for model, _, _ in MODELS:
            for bldgs in ({**FIXED, "T_set_min_night": 17.0}, {**BLDGS, "T_set_min_night": 17.0}):
                with self.subTest(model=model, mode=bldgs["heating_setpoint_mode"]):
                    env = self.envelope(model, bldgs)
                    self.assertAlmostEqual(env.T_set_min - env.T_set_min_night, 3.0)

    def test_room_temperature_of_heating_curve(self):
        site = {"T_ne": -12.0, "T_e": np.array([25.0, 0.0, -12.0])}
        for model, _, _ in MODELS:
            with self.subTest(model=model):
                fixed, envelope = self.envelope(model, FIXED), self.envelope(model, BLDGS)
                self.assertEqual(fixed.T_room_heating_curve, FIXED["T_set_min"])
                # heating curve follows the directly heated rooms, not the mean setpoint
                self.assertAlmostEqual(envelope.T_room_heating_curve, envelope.T_heated)
                self.assertGreater(envelope.T_heated, envelope.T_set_min)
                for env in (fixed, envelope):
                    env.compute_heating_curve(site)
                    supply = env.heating_curve["unclustered"]["Ts_curve"]
                    # room temperature above the heating limit, design supply temperature at T_ne
                    self.assertAlmostEqual(supply[0], env.T_room_heating_curve)
                    self.assertAlmostEqual(supply[2], fixed.heating_curve["unclustered"]["Ts_curve"][2])
                # T_heated (18.5 °C) below 20 °C: lower supply temperature at 0 °C
                self.assertLess(envelope.heating_curve["unclustered"]["Ts_curve"][1],
                                fixed.heating_curve["unclustered"]["Ts_curve"][1])

    def test_mode_is_logged(self):
        for model, _, _ in MODELS:
            with self.subTest(model=model):
                with self.assertLogs("districtgenerator.buildings.thermal", level="DEBUG") as logs:
                    self.envelope(model, FIXED)
                self.assertTrue(any("heating setpoint mode 'fixed'" in line for line in logs.output))


class TestEnvelopeSetpoint(unittest.TestCase):
    """With heating_setpoint_mode = 'envelope', envelopes set the setpoint from H'T of their own building."""

    @classmethod
    def setUpClass(cls):
        cls.prj = Project()
        # Building 0: single family house, building 1: multi family house in the same project
        cls.prj.add_residential(name="ResidentialBuildingTabula", geometry_data="tabula_de_single_family_house",
                                construction_data="tabula_de_standard", year_of_construction=1970,
                                number_of_floors=2, height_of_floors=2.5, net_leased_area=140)
        cls.prj.add_residential(name="ResidentialBuildingTabula", geometry_data="tabula_de_multi_family_house",
                                construction_data="tabula_de_standard", year_of_construction=1970,
                                number_of_floors=4, height_of_floors=2.5, net_leased_area=600)

    def envelope(self, model, construction_data="tabula_de_standard", component_construction_data=None,
                 teaser_id=0, building="SFH"):
        Envelope = thermal.get_envelope_class(model)
        params = {"id": teaser_id, "id_teaser": teaser_id, "year": 1970, "retrofit": 0, "building": building}
        return Envelope(prj=self.prj, building_params=params, construction_data=construction_data,
                        physics=PhysicsConfig().__dict__, design_building_data=BLDGS,
                        component_construction_data=component_construction_data)

    def test_h_t_from_own_areas_and_u_values(self):
        for model, wall, floor in MODELS:
            with self.subTest(model=model):
                env = self.envelope(model)
                areas = [env.A["opaque"][wall], env.A["opaque"]["roof"], env.A["opaque"][floor], env.A["window"]["sum"]]
                h_t = (env.A["opaque"][wall] * env.U["opaque"]["wall"]
                       + env.A["opaque"]["roof"] * env.U["opaque"]["roof"]
                       + 0.8 * env.A["opaque"][floor] * env.U["opaque"][floor]
                       + env.A["window"]["sum"] * env.U["window"]) / sum(areas) + 0.05
                self.assertAlmostEqual(env.H_T_spec, h_t)
                expected = osp.occupant_setpoint(h_t, "SFH", night_setback=NIGHT_SETBACK_CONFIG)
                self.assertAlmostEqual(env.T_set_min, expected["T_set_min"])
                self.assertAlmostEqual(env.T_set_min_night, expected["T_set_min_night"])
                self.assertAlmostEqual(env.T_heated, expected["T_heated"])

    def test_each_retrofitted_component_raises_setpoint(self):
        for model, _, _ in MODELS:
            standard = self.envelope(model)
            retrofit = self.envelope(model, "tabula_de_retrofit")
            for component in ("wall", "window", "roof", "floor"):
                with self.subTest(model=model, component=component):
                    partial = self.envelope(model, component_construction_data={component: "tabula_de_retrofit"})
                    self.assertLess(partial.H_T_spec, standard.H_T_spec)
                    self.assertGreater(partial.H_T_spec, retrofit.H_T_spec)
                    self.assertGreater(partial.T_set_min, standard.T_set_min)
                    self.assertLess(partial.T_set_min, retrofit.T_set_min)

    def test_building_type_of_own_building(self):
        # The multi family house is not the first building of the project
        for model, _, _ in MODELS:
            with self.subTest(model=model):
                mfh = self.envelope(model, teaser_id=1, building="MFH")
                expected = osp.occupant_setpoint(mfh.H_T_spec, "MFH")
                self.assertAlmostEqual(mfh.partially_heated_portion, expected["indirectly_heated_share"])
                self.assertLessEqual(mfh.partially_heated_portion, 0.30)


class TestDesignHeatLoad(unittest.TestCase):
    """The design heat load uses the design indoor temperature (20 °C), not the occupant setpoint."""

    SITE = {"T_ne": -12.0, "T_me": 9.5}

    def test_heat_load_at_design_temperature(self):
        prj = Project()
        prj.add_residential(name="ResidentialBuildingTabula", geometry_data="tabula_de_single_family_house",
                            construction_data="tabula_de_standard", year_of_construction=1970,
                            number_of_floors=2, height_of_floors=2.5, net_leased_area=140)
        params = {"id": 0, "id_teaser": 0, "year": 1970, "retrofit": 0, "building": "SFH"}
        for model, floor in (("5R1C", "floor"), ("7R2C", "groundfloor")):
            with self.subTest(model=model):
                env = thermal.get_envelope_class(model)(prj=prj, building_params=params,
                                                        construction_data="tabula_de_standard",
                                                        physics=PhysicsConfig().__dict__, design_building_data=BLDGS)
                self.assertLess(env.T_set_min, 20.0)  # occupant setpoint of the unrenovated building
                self.assertEqual(env.T_design_heating, BLDGS["T_set_min"])

                H = env._calcTransmissionCoefficients()
                t_design = BLDGS["T_set_min"]
                f_g2 = (t_design - self.SITE["T_me"]) / (t_design - self.SITE["T_ne"])
                expected = (H["envelope_air"] + H["vent"] + H[floor] * 1.45 * f_g2) * (t_design - self.SITE["T_ne"])
                self.assertAlmostEqual(env.calcHeatLoad(self.SITE, night_setback=0, method="design"), expected)

                # The occupant setpoint does not change the heat load
                env.T_set_min = 12.0
                self.assertAlmostEqual(env.calcHeatLoad(self.SITE, night_setback=0, method="design"), expected)


class TestFloorFactor5R1C(unittest.TestCase):
    """The 5R1C model reduces the floor losses with F_x = 0.8 (DIN/TS 18599-2, Table 6, footnote a), as H'T."""

    def test_floor_factor(self):
        self.assertAlmostEqual(osp.F_X_GROUND, 0.8)
        prj = Project()
        prj.add_residential(name="ResidentialBuildingTabula", geometry_data="tabula_de_single_family_house",
                            construction_data="tabula_de_standard", year_of_construction=1970,
                            number_of_floors=2, height_of_floors=2.5, net_leased_area=140)
        params = {"id": 0, "id_teaser": 0, "year": 1970, "retrofit": 0, "building": "SFH"}
        env = thermal.get_envelope_class("5R1C")(prj=prj, building_params=params,
                                                 construction_data="tabula_de_standard",
                                                 physics=PhysicsConfig().__dict__, design_building_data=BLDGS)
        env.calcNormativeProperties(np.zeros((5, 1)), np.zeros(1))
        self.assertAlmostEqual(env.b_floor, osp.F_X_GROUND)


class TestPreboundRebound(unittest.TestCase):
    """
    Direction of the occupant setpoints against the findings of UBA (2022), chapter 3.1: occupants of poor buildings
    heat less than the norm (20 °C) assumes (prebound), occupants of well insulated buildings more (rebound).
    """

    def test_prebound_and_rebound(self):
        prj = Project()
        prj.add_residential(name="ResidentialBuildingTabula", geometry_data="tabula_de_single_family_house",
                            construction_data="tabula_de_standard", year_of_construction=1970,
                            number_of_floors=2, height_of_floors=2.5, net_leased_area=150)
        params = {"id": 0, "id_teaser": 0, "year": 1970, "retrofit": 0, "building": "SFH"}
        for model in ("5R1C", "7R2C"):
            with self.subTest(model=model):
                setpoints = {
                    construction: thermal.get_envelope_class(model)(
                        prj=prj, building_params=params, construction_data=construction,
                        physics=PhysicsConfig().__dict__, design_building_data=BLDGS).T_set_min
                    for construction in ("tabula_de_standard", "tabula_de_retrofit")}
                self.assertLess(setpoints["tabula_de_standard"], 20.0)
                self.assertGreater(setpoints["tabula_de_retrofit"], 20.0)


if __name__ == "__main__":
    unittest.main()
