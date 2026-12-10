# -*- coding: utf-8 -*-
"""
Tests of the heating setpoint from the specific transmission heat loss H'T (occupant behaviour, UBA 2022).

Covers the functions in buildings/thermal/occupant_setpoint.py and their use in the 5R1C and 7R2C envelopes.
"""
import unittest

import numpy as np
from teaser.project import Project

from districtgenerator.buildings import thermal
from districtgenerator.buildings.thermal import occupant_setpoint as osp
from districtgenerator.settings.defaults import DesignBuildingConfig, PhysicsConfig

BLDGS = DesignBuildingConfig().__dict__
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

    def test_setpoint_falls_with_h_t(self):
        setpoints = [osp.occupant_setpoint(h_t, "SFH")["T_set_min"] for h_t in np.linspace(0.2, 1.2, 21)]
        self.assertTrue(all(a >= b for a, b in zip(setpoints, setpoints[1:])))

    def test_non_residential_raises(self):
        with self.assertRaises(ValueError):
            osp.occupant_setpoint(0.5, "OB")


class TestEnvelopeSetpoint(unittest.TestCase):
    """Envelopes set the setpoint from H'T of their own building."""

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
                expected = osp.occupant_setpoint(h_t, "SFH")
                self.assertAlmostEqual(env.T_set_min, expected["T_set_min"])
                self.assertAlmostEqual(env.T_set_min_night, expected["T_set_min_night"])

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


class TestFloorFactor5R1C(unittest.TestCase):
    """The 5R1C model reduces the floor losses with F_x = 0.8 (DIN/TS 18599-2, Table 6, footnote a)."""

    def test_floor_factor_in_transmission(self):
        prj = Project()
        prj.add_residential(name="ResidentialBuildingTabula", geometry_data="tabula_de_single_family_house",
                            construction_data="tabula_de_standard", year_of_construction=1970,
                            number_of_floors=2, height_of_floors=2.5, net_leased_area=140)
        params = {"id": 0, "id_teaser": 0, "year": 1970, "retrofit": 0, "building": "SFH"}
        env = thermal.get_envelope_class("5R1C")(prj=prj, building_params=params,
                                                 construction_data="tabula_de_standard",
                                                 physics=PhysicsConfig().__dict__, design_building_data=BLDGS)
        steps = 3
        env.calcNormativeProperties(np.zeros((5, steps)), np.zeros(steps))

        self.assertAlmostEqual(env.b_floor, 0.8)
        np.testing.assert_allclose(env.b_tr["floor"], 0.8)
        np.testing.assert_allclose(env.b_tr["wall"], 1.0)
        expected = (env.A["opaque"]["wall"] * env.U["opaque"]["wall"]
                    + env.A["opaque"]["roof"] * env.U["opaque"]["roof"]
                    + 0.8 * env.A["opaque"]["floor"] * env.U["opaque"]["floor"])
        for t in range(steps):
            self.assertAlmostEqual(env.H_tr_em[t], expected)


class TestPlausibilityUBA(unittest.TestCase):
    """
    Plausibility of the occupant setpoints against the findings of UBA (2022), chapter 3.1.

    Measured consumption lies below the norm demand for poor buildings (prebound) and above it for very good
    buildings (rebound); only about 60 % of the calculated savings of a retrofit are achieved (UBA example: 76 of
    125 kWh/m²a; model calculation with adjusted standard values: 78 of 165 kWh/m²a, i.e. 47 %).

    Steady-state estimate without gains: heating demand proportional to (H_T + H_ve) * (T_set - theta_e) with a mean
    outdoor temperature of the heating period. This checks the order of magnitude only, not the simulation.
    """

    T_E_HEATING_PERIOD = 4.0  # mean outdoor temperature of the heating period in °C (approx. Germany)
    T_NORM = 20.0  # standard room temperature of residential buildings, DIN/TS 18599-10, Table 5

    @classmethod
    def setUpClass(cls):
        cls.prj = Project()
        cls.prj.add_residential(name="ResidentialBuildingTabula", geometry_data="tabula_de_single_family_house",
                                construction_data="tabula_de_standard", year_of_construction=1970,
                                number_of_floors=2, height_of_floors=2.5, net_leased_area=150)
        physics = PhysicsConfig().__dict__
        params = {"id": 0, "id_teaser": 0, "year": 1970, "retrofit": 0, "building": "SFH"}
        cls.envelopes = {
            construction: thermal.get_envelope_class("5R1C")(
                prj=cls.prj, building_params=params, construction_data=construction, physics=physics,
                design_building_data=BLDGS)
            for construction in ("tabula_de_standard", "tabula_de_retrofit")}
        cls.h_ve = physics["rho_air"] * physics["c_p_air"] / 3600 * BLDGS["ventilation_rate"]

    def demand(self, env, t_set):
        """Steady-state heating demand indicator in W."""
        area = env.A["opaque"]["wall"] + env.A["opaque"]["roof"] + env.A["opaque"]["floor"] + env.A["window"]["sum"]
        return (env.H_T_spec * area + self.h_ve * env.V) * (t_set - self.T_E_HEATING_PERIOD)

    def test_prebound_and_rebound(self):
        standard = self.envelopes["tabula_de_standard"]
        retrofit = self.envelopes["tabula_de_retrofit"]
        # Poor building: occupants heat less than the norm assumes; well insulated building: more
        self.assertLess(standard.T_set_min, self.T_NORM)
        self.assertGreater(retrofit.T_set_min, self.T_NORM)

    def test_share_of_calculated_savings(self):
        standard = self.envelopes["tabula_de_standard"]
        retrofit = self.envelopes["tabula_de_retrofit"]
        savings_occupant = self.demand(standard, standard.T_set_min) - self.demand(retrofit, retrofit.T_set_min)
        savings_norm = self.demand(standard, self.T_NORM) - self.demand(retrofit, self.T_NORM)
        share = savings_occupant / savings_norm
        # UBA 2022: about 60 % (literature) or 47 % (model calculation) of the calculated savings are achieved
        self.assertGreater(share, 0.45)
        self.assertLess(share, 0.80)


if __name__ == "__main__":
    unittest.main()
