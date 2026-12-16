"""
The buildings of a district: scenario file, initialization and creation of building models.
"""
import logging
import datetime
import io
import os
import random as rd
import re

import numpy as np
import pandas as pd
from teaser.project import Project

from districtgenerator.buildings import building_data, thermal
from districtgenerator.buildings.profiles.users import RES_BUILDINGS, Users
from districtgenerator.buildings.typology import mixed_use, non_residential, residential, retrofit_components
from districtgenerator.file_io import profile_store
from districtgenerator.buildings.scenario_validation import COMPAS_PV_COLUMN, PV_SIDE_COLUMNS, validate_scenario
from districtgenerator.settings.defaults import DesignBuildingConfig
from districtgenerator.utilities.randomness import building_seed, geometry_random, seeded_random_state

logger = logging.getLogger(__name__)

SPACES_AROUND_DELIMITER = re.compile(r"[ \t]*;[ \t]*")


def parse_position(val):
    """
    Parse a building position from a scenario file into a tuple of floats.

    Used as converter for the "position" column when reading the scenario CSV file.
    For example, "(12.3,45.6)" and ('1', '2', '.', '3', ',', '4', '5', '.', '6') both become (12.3, 45.6).

    Parameters
    ----------
    val : str, tuple or list
        Comma-separated coordinates as a string, optionally in parentheses, or the characters
        of such a string as a tuple or list. Values of any other type are returned unchanged.

    Returns
    -------
    tuple of float or object
        Parsed coordinates, or `val` unchanged if it is not a string, tuple or list.

    Raises
    ------
    ValueError
        If a coordinate cannot be converted to a float, e.g. for an empty string.
    TypeError
        If a tuple or list contains anything other than strings.
    """
    # If the input is a string like "(12.3,45.6)", parse it into a tuple of floats.
    if isinstance(val, str):
        return tuple(float(x.strip()) for x in val.strip("()").split(","))
    # If the input is a tuple or list of characters like ('1', '2', '.', '3', ',', '4', '5', '.', '6')
    elif isinstance(val, (tuple, list)):
        pos_str = "".join(val)
        return tuple(float(x.strip()) for x in pos_str.strip("()").split(","))
    # For other data types, return the value as is.
    return val


def load_scenario(scenario_file_path, scenario_name, design_building_data=None):
    """
    Read the scenario file of a district and validate its values.

    Parameters
    ----------
    scenario_file_path : str
        Folder of the scenario files.
    scenario_name : str
        Name of the scenario file without extension.
    design_building_data : dict, optional
        Building design configuration with the allowed ``buildings_short``, ``retrofit_short`` and
        ``construction_type_short``. Defaults to the values of ``DesignBuildingConfig``.

    Returns
    -------
    pandas.DataFrame
        One row per building, indexed by building id.

    Raises
    ------
    ValueError
        If the scenario file contains invalid values (see ``scenario_validation.validate_scenario``).
    """
    # %% load scenario file with building information
    with open(os.path.join(scenario_file_path, f"{scenario_name}.csv"), encoding="utf-8-sig") as file:
        text = file.read()
    # Spaces around the delimiters (e.g. columns aligned by hand or by an editor) are removed; files without such
    # spaces are read unchanged. Spaces inside a value, e.g. in "(12.3, 45.6)", are kept.
    text = SPACES_AROUND_DELIMITER.sub(";", text)
    text = "\n".join(line.strip(" \t") for line in text.splitlines())
    scenario = (pd.read_csv(io.StringIO(text), delimiter=";",
                            converters={"position": parse_position}).set_index("id", drop=False))

    # Determine for each building if a dhw_heater is set
    if "dhw_heater" not in scenario.columns:
        scenario["dhw_heater"] = None
    else: 
        # Replace empty values, NaNs, and 0 with None
        scenario["dhw_heater"] = scenario["dhw_heater"].replace({np.nan: None, "": None, 0: None, "0": None, 0.0: None})
        # Replace 1 values with "EH_DHW"
        scenario["dhw_heater"] = scenario["dhw_heater"].replace({1: "EH_DHW", "1": "EH_DHW", 1.0: "EH_DHW"})

    # Validate all values before generating buildings/demands.
    if design_building_data is None:
        design_building_data = DesignBuildingConfig().__dict__
    validate_scenario(scenario,
                      building_types=design_building_data["buildings_short"],
                      retrofit_levels=design_building_data["retrofit_short"],
                      construction_types=design_building_data["construction_type_short"],
                      scenario_name=f"{scenario_name}.csv")

    # compas (aix-heat-dev): f_PV is the PV share of the TABULA roof on side gamma_PV, as in the former compas
    # branch. As f_PV1/f_PV2 all sizing and reporting code works unchanged; with PV_ROOF_SEGMENTS the roof
    # segments are used instead where available (energy_systems/roof_pv.py).
    if COMPAS_PV_COLUMN in scenario.columns and not all(column in scenario.columns for column in PV_SIDE_COLUMNS):
        scenario["f_PV1"] = scenario[COMPAS_PV_COLUMN].astype(float)
        scenario["f_PV2"] = 0.0

    return scenario


def initialize_buildings(data):
    """
    Fill district with buildings from scenario file.

    Parameters
    ----------
    scenario_name: string, optional
        Name of scenario file to be read. The default is 'example'.

    Returns
    -------
    None.
    """
    duration = datetime.timedelta(minutes=1)
    num_sfh = 0
    num_mfh = 0
    name_pool = []
    data.building_dict = {}

    # initialize buildings for scenario
    # loop over all buildings
    for bldg_id, row in data.scenario.iterrows():
        bldg_id = int(bldg_id)
        building = {}

        # Store features of the observed building
        building["buildingFeatures"] = row.copy()
        building["buildingFeatures"]["original_bldg_id"] = bldg_id # Used for tracking the building throughout the mixed building splitting and combining process


        # Unique name = "<scenario>_<id>_<building type>" or "<id>_<building type>", see PROFILE_NAMES
        name = profile_store.building_name(data.scenario_name, bldg_id, row['building'], data.profile_names)
        if name in name_pool:
            logger.warning(f"Building id {bldg_id} ({row['building']}) appears more than once in the scenario: "
                           f"only the first row is used.")
            continue
        name_pool.append(name)

        building["unique_name"] = name
        data.district.append(building)
        data.building_dict[bldg_id] = len(data.district) - 1

        # Count for time estimate
        if row["building"] in ("SFH", "TH"):
            num_sfh += 1
        elif row["building"] in ("MFH", "AB"):
            num_mfh += 1

    # Rough time estimate
    duration += datetime.timedelta(seconds=3 * num_sfh + 12 * num_mfh)
    logger.info(f"Estimated calculation time for {len(data.district)} buildings: about {duration}.")
    # split mixed-use buildings into main and secondary parts
    mixed_use.split_mixed_buildings(data)


def generate_buildings(data):
    """
    Create the building models of the district: geometry, envelope, users and design loads.

    Returns
    -------
    None.
    """

    # %% load general building information
    # contains definitions and parameters that affect all buildings
    bldgs = data.design_building_data

    # %% create TEASER project
    # create one project for the whole district
    prj = Project()
    prj.name = data.scenario_name

    for building in data.district:
        building_random = geometry_random(data, building["buildingFeatures"])

        # convert short names into designation needed for TEASER
        building_type = bldgs["buildings_long"][bldgs["buildings_short"].index(building["buildingFeatures"]["building"])]

        # add buildings to TEASER project
        if building_type in {"single_family_house", "multi_family_house", "terraced_house", "apartment_block"}:
            construction_data = residential.add_residential_building(prj, building, building_type, bldgs,
                                                                     building_random)

            # retrofit level per envelope component (partial retrofit); stored in the building features
            retrofit_seed = building_seed(data.random_seed, building["buildingFeatures"], "retrofit")
            retrofit_random = rd if retrofit_seed is None else rd.Random(retrofit_seed)
            levels = retrofit_components.resolve_component_levels(building["buildingFeatures"], retrofit_random)
            for component, level in levels.items():
                building["buildingFeatures"][retrofit_components.COMPONENT_COLUMNS[component]] = level
            component_construction_data = retrofit_components.component_construction_data(levels, bldgs)

            # %% create envelope object based on choosen building thermal model and
            # containing all physical data of the envelope
            building["thermal_model"] = data.design_building_data["thermal_model_type"]
            Envelope = thermal.get_envelope_class(building["thermal_model"])

            building["envelope"] = Envelope(prj=prj,
                                            building_params=building["buildingFeatures"],
                                            construction_data=construction_data,
                                            physics=data.physics,
                                            design_building_data=data.design_building_data,
                                            SIA2024=data.SIA2024,
                                            component_construction_data=component_construction_data)
            if hasattr(building["envelope"], "compute_heating_curve"):
                building["envelope"].compute_heating_curve(
                    data.site, mode="unclustered"
                )

        else: # Non-residential buildings
            nrb_prj, construction_type = non_residential.create_non_residential_building(
                building, bldgs, data.total_building_area)

            # %% create envelope object containing all physical data of the envelope
            # NOTE: For non-residential buildings, the available input data
            # only supports the 5R1C thermal model. A 7R2C mode is not
            # feasible here due to missing parameters for VDI 6007 modeling.
            building["thermal_model"] = "5R1C"
            Envelope = thermal.get_envelope_class(building["thermal_model"])

            building["envelope"] = Envelope(prj=nrb_prj,
                                            building_params=building["buildingFeatures"],
                                            construction_data=construction_type,
                                            physics=data.physics,
                                            design_building_data=data.design_building_data,
                                            SIA2024=data.SIA2024)
            building["envelope"].compute_heating_curve(
                data.site, mode="unclustered"
            )

        # %% create user object
        # containing number occupants, electricity demand,...
        # Flats and occupants of residential buildings may be given in the scenario (optional columns)
        if building["buildingFeatures"]["building"] in RES_BUILDINGS:
            nb_flats, nb_occ = building_data.flats_and_occupants(building["buildingFeatures"])
        else:
            nb_flats, nb_occ = None, None
        user_seed = building_seed(data.random_seed, building["buildingFeatures"], "users")
        with seeded_random_state(user_seed):
            building["user"] = Users(building=building["buildingFeatures"]["building"],
                                     area=building["buildingFeatures"]["area"],
                                     year_of_construction=building["buildingFeatures"]["year"],
                                     retrofit=building["buildingFeatures"]["retrofit"],
                                     SIA2024=data.SIA2024, random_seed=user_seed,
                                     fast_el_profiles=data.fast_el_profiles,
                                     nb_flats=nb_flats, nb_occ=nb_occ)

        night_setback = building["buildingFeatures"]["night_setback"]
        # %% calculate design heat loads
        # at norm outside temperature
        building["envelope"].heatload = building["envelope"].calcHeatLoad(site=data.site, method="design", night_setback = night_setback)
        # at bivalent temperature
        building["envelope"].bivalent = building["envelope"].calcHeatLoad(site=data.site, method="bivalent", night_setback = night_setback)
        # at heating limit temperature
        building["envelope"].heatlimit = building["envelope"].calcHeatLoad(site=data.site, method="heatlimit", night_setback = night_setback)
        # for drinking hot water
        building["envelope"].dhwpower = bldgs["dhwpower"][bldgs["buildings_short"].index(building["user"].building)] * building["buildingFeatures"]["area"]

        # %% calculate design cooling load
        building["envelope"].coolingload = building["envelope"].calcCoolingLoad(site=data.site, nb_occ=np.sum(building["user"].nb_occ))

        index = bldgs["buildings_short"].index(building["buildingFeatures"]["building"])
        building["buildingFeatures"] = building["buildingFeatures"].copy()
        building["buildingFeatures"]["mean_drawoff_dhw"] = bldgs["mean_drawoff_vol_per_day"][index]
