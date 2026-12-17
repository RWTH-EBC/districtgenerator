![E.ON EBC RWTH Aachen University](https://raw.githubusercontent.com/RWTH-EBC/districtgenerator/master/img/EBC_Logo.png)

# DistrictGenerator

[![License](http://img.shields.io/:license-mit-blue.svg)](http://doge.mit-license.org)
[![Documentation](https://rwth-ebc.github.io/districtgenerator/master/docs/doc.svg)](https://rwth-ebc.github.io/districtgenerator/master/docs/README.html)

With the DistrictGenerator, we present an python-based open-source tool aimed at urban planners, energy suppliers,
housing associations, engineering firms, architectural professionals, as well as academic and research institutions.
Starting from a small set of building and scenario information, DistrictGenerator creates archetype-based
building models, generates time-resolved demand and generation profiles, sizes decentralized and central energy-system 
technologies, optimizes their operation, and evaluates district scenarios using technical, economic, and environmental
key performance indicators. Consequently, users can discern actionable measures to harmonize energy supply.

The DistrictGenerator is being developed at [RWTH Aachen University, E.ON Energy
Research Center, Institute for Energy Efficient Buildings and Indoor
Climate](https://www.ebc.eonerc.rwth-aachen.de/cms/~dmzz/E-ON-ERC-EBC/?lidx=1).

## General Motivation

In the early stages of neighborhood planning, crucial data such as demand profiles of electricity, heating, 
domestic hot water, and occupancy profiles are often not available. The absence of this data hampers 
accurate evaluations of energy systems in districts. The DistrictGenerator seeks to advance the applicability 
of sustainable, cross-sectoral energy systems in neighborhoods, with a specific emphasis on exploiting synergy 
potentials among buildings of diverse usage structures through integrated concepts. We summarize the key contributions 
of the DistrictGenerator as follows:

- An open-source tool with minimal input requirements. Leveraging pre-set elements and default values of temporally 
  resolved demand profiles, as well as decentralized heat generator sizing conforming to DIN standards.

- The tool enables the bottom-up representation of entire urban structures through neighborhood models, affording a 
  sufficiently detailed analysis foundation.

- Facilitation of central operational optimization and presentation of analytical results and key performance 
  indicators. This supports the examination of various neighborhood types and supply scenarios concerning technology 
  selection and penetrations. We thereby create a platform for early-stage comparison of neighborhood concepts 
  with the flexibility of selecting different variants, given the tool's rapid recalculations.

## Overview

DistrictGenerator combines building archetypes, stochastic user behavior, reduced-order thermal building models, 
renewable generation models, energy-system sizing, time-series aggregation, mathematical optimization, and 
post-processing in one reproducible Python workflow.

Typical applications include:
- Generation of a bottom-up representation of neighborhoods with synthetic building data,
- Generation of synthetic building specific energy-demand and generation time series for entire neighborhoods 
  with different building types and usage structures,
- Analysis of heat pumps, photovoltaic systems, storage systems, electric vehicles, and district heating,
- Investigation of decentralized and centralized energy-supply concepts,
- Sizing of energy technologies and evaluation of energy-system operation and its technologies.

DistrictGenerator covers four main parts of a district energy-system study:
1. DistrictGenerator creates building-level representations from basic information such as building type,
construction year, retrofit state, construction type, floor area, and selected energy technologies. Residential 
building archetypes are enriched using TEASER and building-stock information based on TABULA. Non-residential 
buildings are represented using dedicated archetype data and use-specific assumptions, including data derived from 
SIA 2024.
2. DistrictGenerator generates building-specific profiles for space heating, space cooling,
domestic hot water, household electricity, occupancy, internal heat gains, photovoltaic generation,
solar-thermal generation, and electric-vehicle availability and charging.
3. DistrictGenerator models and evaluates decentralized building energy systems as well as central district 
energy systems. Technologies include heat pumps, electric heaters, boilers, biomass boilers, oil boilers,
hydrogen boilers, combined heat and power units, fuel cells, district heating, photovoltaic systems, 
solar-thermal collectors, batteries, thermal energy storage, electric vehicles, compression chillers, and wind turbines.
Representative time periods are generated using k-medoids clustering to reduce the computational effort of annual 
optimization. Optimization is formulated with Pyomo. The example configuration uses the open-source solver HiGHS,
which is installed with the requirements. Other solvers (`gurobi`, `cbc`, `glpk`, `scip`) can be selected with
`SOLVER_NAME` in the `.env` configuration file; commercial solvers such as Gurobi require a license.
4. Simulation and optimization results are evaluated using technical, economic, and environmental key performance 
indicators. They include annual energy demands, grid imports and exports, renewable generation, peak loads,
self-consumption and coverage indicators, energy-carrier consumption, investment and annualized costs,
operation costs, CO₂ emissions, and technology-specific energy balances. Results are additionally summarized in 
a configurable PDF district energy certificate.

## Getting started

### Install the DistrictGenerator

To install, first clone this repository with
```
git clone https://github.com/RWTH-EBC/districtgenerator
```
and secondly run:
```
pip install -e districtgenerator
```
Editable installation is recommended for researchers who want to inspect, extend, or modify the source code.

Once you have installed the DistrictGenerator, you can check the [examples](https://github.com/RWTH-EBC/districtgenerator/blob/master/docs/EXAMPLES.md) 
to learn how to use the different components.

### Minimum manual required input data

To generate your district, you need to know some information about its buildings. 
The minimal input data set was defined following the [TABULA archetype approach](https://webtool.building-typology.eu/#bm):

- id: building ID (just numerate the buildings, every id must be unique)
- building: building type
  - residential: SFH = single family house, TH = terraced house, MFH = multi family house, AB = apartment block
  - non-residential: OB = office building, SC = school, GS = grocery store, RE = restaurant, UNI = research building,
    HOSPITAL = healthcare building, CULTURE = cultural building, SPORT = sports hall, RETAIL = retail building,
    WORKSHOP = workshop building
  - mixed use: two types joined with `+`, at least one of them residential, e.g. MFH+RETAIL, AB+GS or MFH+RE
- year: construction year (the calendar year in which the building was constructed, at least 1860)
- construction_type: building thermal mass (0 = lightweight construction, 1 = medium construction, 2 = heavyweight construction)
- retrofit: retrofit state according to TABULA (0: existing state, 1: usual refurbishment, 2: advanced refurbishment).
  With component retrofit states (see below), retrofit is the lowest state of the envelope: it sets the heating
  curve (supply temperature), because the heating system has to cover the weakest component.
- retrofit_wall, retrofit_window, retrofit_roof, retrofit_floor (optional, residential buildings only): retrofit state
  of one envelope component (same values as retrofit). Empty or missing: the component gets the value of retrofit.
  Only set the components that are retrofitted beyond retrofit, e.g. retrofit = 0 and retrofit_window = 1 for new
  windows. A component state must not be lower than retrofit; if all four columns are set, at least one must equal
  retrofit (otherwise set retrofit to the lowest component state).
- partial_retrofit (optional, residential buildings only): 1 = partially retrofitted building. One to three
  components are drawn at random and get retrofit state 1, the others stay in the existing state (number of measures
  and component preferences according to IWU, Datenerhebung Wohngebäudebestand 2016, Tables 63 and 64). Requires
  retrofit = 0 and empty component columns. Set RANDOM_SEED for a repeatable draw.
- area: reference floor area (given in square meters, > 0)
- night_setback: night temperature setback (0 = no night setback, 1 = with night setback)
- heater: selected heat generator type (HP = heat pump, GHP/BHP/H2HP/OHP = hybrid heat pump with gas/biomass/hydrogen/oil
  boiler, BOI = gas boiler, BBOI/OBOI/H2BOI = biomass/oil/hydrogen boiler, EH = electric heater, CHP = combined heat
  and power, FC = fuel cell, DH = district heating, heat_grid = local heat network of the district).
  Use `opt` or a candidate list such as `opt:[HP,BOI]` to select the cheapest feasible
  heating concept with existing sizing rules.
- dhw_heater (optional): selected domestic hot water generator type (0 or empty: no decentral domestic hot water generator, 1 or EH_DHW = electric heater)
- cooling: calculation of cooling demand (0 = no cooling, 1 = with cooling)
- cooler (optional): cooling supply (`CC` = local compression chiller, `cooling_grid` = network cooling).
  If omitted, `heater=heat_grid` uses network cooling; other heaters use local CC.
  Only applies when `cooling=1`.
- EV: electric vehicle share - fraction between 0 and 1 representing the proportion of electric vehicles in the building's total vehicle inventory
- f_TES: thermal energy storage size in liters per kW heating capacity of the heat generation system (>= 0)
- f_BAT: battery storage size in Wh per W of PV system power (Wh/W_PV, >= 0)
- f_PV1: fraction of total roof area covered with photovoltaics (the side with azimuth angle gamma_PV, based on TABULA building typology roof area data)
- f_PV2: other side of the roof (f_PV1 + f_PV2 must not exceed 1)
- f_STC: fraction of roof area equipped with solar thermal collectors (based on TABULA building typology roof area data)
- gamma_PV: azimuth angle of roof side 1 in degrees (0° = south-facing orientation, east negative, west positive)
- ev_charging: electric vehicle charging behavior (bi_directional = charging and discharging with use as electricity storage, on_demand = charging as needed, intelligent = optimized charging)

Optional building data, e.g. from 3D city models or a census (empty cells or missing columns keep the estimates;
invalid or inconsistent values are logged as a warning and replaced by the estimate or fallback in brackets):

- number_of_floors (optional): number of floors of a residential building, whole number >= 1 (estimated from the floor area)
- height (optional): height of a residential building in m; the storey height is height / number_of_floors if it lies
  between 2.5 m and 4.0 m (otherwise 3.3 m before 1960, 2.5 m from 1960)
- nb_flats (optional): number of flats of a residential building, whole number >= 1 (estimated from the floor area)
- nb_occ (optional): occupants per flat as a list with one entry per flat, each 1 to 5, e.g. `[2, 3]`; only used
  together with nb_flats (if the list does not match nb_flats: 2 occupants per flat; without nb_occ: drawn per flat)

The example_decentral.csv file can be used as [template](https://github.com/RWTH-EBC/districtgenerator/blob/master/districtgenerator/data/inputs/scenarios/example_decentral.csv).

The scenario file is checked when it is loaded. Invalid values, missing columns or empty cells stop the run with one
error message that lists every error with building id, column, given value and allowed values. Values that are valid
but implausible only produce a warning: a construction year in the future, an area below 20 m² or above 100000 m²,
f_TES above 200 l/kW, f_BAT above 5 Wh/W, gamma_PV outside -180° to 180°, and unknown columns.

### Additional configuration categories and input data

All default values are defined in [defaults.py](https://github.com/RWTH-EBC/districtgenerator/blob/master/districtgenerator/settings/defaults.py), which is the single
source of truth. General modeling assumptions are managed through Pydantic-based configuration classes. Without
`env_path`, the Datahandler uses these defaults.

To override values, create your own file in [data/inputs/configs](https://github.com/RWTH-EBC/districtgenerator/tree/master/districtgenerator/data/inputs/configs)
(e.g. `.env.CONFIG.MYPROJECT`) that contains **only the parameters you want to change**, and load it with
`Datahandler(env_path=".env.CONFIG.MYPROJECT")`. Files in other locations can be loaded with an absolute path.

[.env.CONFIG.EXAMPLE](https://github.com/RWTH-EBC/districtgenerator/blob/master/districtgenerator/data/inputs/configs/.env.CONFIG.EXAMPLE) lists all parameters with description,
unit and default value. Copy the lines you need and remove the leading `# `. The EXAMPLE is generated from
`defaults.py` and must not be edited by hand. After changing `defaults.py`, regenerate it with
`python -m districtgenerator.settings.generate_env_example`. Own files in `data/inputs` are
ignored by git (except the shipped examples).

The configuration includes assumptions and parameters related to location and weather, temporal resolution,
heating and cooling periods, building design conditions, thermal building model, economic parameters, energy prices,
emission factors, heating networks, central and decentralized technologies, optimization, solver settings, and
report generation.

All data is located in `districtgenerator/data`. It separates user inputs from reference data:

* `inputs`: what you set up for a calculation
  * `configs`: configuration files (generated template `.env.CONFIG.EXAMPLE`, shared configs and your own `.env.CONFIG.*` files)
  * `scenarios`: scenario files (.csv) with the buildings of a district
* `reference`: data read by the districtgenerator that usually does not have to be changed
  * `site`: postal codes, coordinates, weather stations and cooling load zones
  * `weather`: test reference years (TRY) of the DWD
  * `buildings`: SIA 2024, non-residential archetypes, lighting and car data
  * `energy_systems`: pipe specifications, wind turbine power curves and heat pump COP time series
  * `report`: translations for the PDF certificate
* `raw`: source data and scripts used to create the reference data; the districtgenerator does not read this folder

If you work directly in the repository, put your own files into `data/inputs`. Files there are ignored by git, except
the shipped examples (`example_*.csv`, `.env.CONFIG.EXAMPLE`, `.env.CONFIG.FREIBURG`). To adapt an example, copy it
under a new name instead of editing it.

If you use the districtgenerator within an own project (e.g. installed with pip), create a folder for it anywhere in
that project and pass it to the Datahandler as `project_path`. It does not have to be the top level of your project,
a subfolder keeps it apart from your other data:

```
your_project/
  data/
    ...                          (other data of your project)
    districtgenerator/           <- project_path
      configs/     .env.CONFIG.MYPROJECT
      scenarios/   my_district.csv
      results/     (created automatically)
```

```python
data = Datahandler(project_path="data/districtgenerator", scenario_name="my_district", env_path=".env.CONFIG.MYPROJECT")
```

The subfolders correspond to these folders in the repository:

| Repository                                | Project folder               |
|-------------------------------------------|------------------------------|
| `districtgenerator/data/inputs/configs`   | `<project_path>/configs`     |
| `districtgenerator/data/inputs/scenarios` | `<project_path>/scenarios`   |
| `districtgenerator/results`               | `<project_path>/results`     |

A relative `env_path` is searched first in `<project_path>/configs` and then in `data/inputs/configs`, so the shipped
configs can still be used. Configuration files directly in `<project_path>` are not found by name. `scenario_file_path` and `resultPath` override the project subfolders if given.
See [e11_own_project.py](https://github.com/RWTH-EBC/districtgenerator/blob/master/examples/e11_own_project.py) for a complete example.
The former parameters `filePath` and `srcPath` are deprecated and ignored. 
Fixed data such as the file format of the TRY weather data, the cooling load zones and the soil properties are constants
in `settings/defaults.py` and cannot be changed via a config file.

In your own config file, set `RANDOM_SEED=42` for repeatable stochastic building and demand profiles; 
leave it empty for unrestricted randomness. Set `DESIGN_ENERGY_HUB=True` to request an energy hub without a thermal network. 
Enable technologies separately, e.g. `C_PV__FEASIBLE=True`. Heating networks trigger hub design automatically.

The heating setpoint of residential buildings is fixed by default (`T_set_min` = 20 °C, `T_set_min_night` = 18 °C).
Set `HEATING_SETPOINT_MODE=envelope` to model occupant behaviour instead: the setpoint then follows H'T of the
envelope (UBA 2022: 18 to 22 °C in the directly heated rooms, indirectly heated rooms at 15 °C), so unrenovated
buildings are heated less and retrofitted buildings more. The heating curve then follows the setpoint of the directly
heated rooms. In both modes, the design heat load uses `T_set_min` (DIN/TS 12831-1) and the night setback is
`T_set_min - T_set_min_night` (2 K by default; UBA 2022 assumes 3 K, i.e. `T_SET_MIN_NIGHT=17`).

## Workflow of the DistrictGenerator

The district generator integrates multiple open-source tools and databases. 
The figure below visualizes the dependencies of external tools and data with internal 
functions. The user input for the parameterization of a neighborhood consists 
of a minimum of data. First, the user enters the number of buildings and basic 
information about each building, namely the building type, year of construction, 
retrofit level, and net floor area. The number of buildings to be calculated is 
not limited by the program. Optionally, the site of the district, the time 
resolution of the profiles and the test reference year (TRY) for weather data 
can be modified. The `Datahandler` runs the following steps; `generateDistrictComplete` runs steps 1 to 7
in one call. Each step names the package that implements it.

```mermaid
flowchart TD
    input[/"Scenario file (.csv) and .env.CONFIG file"/] --> env
    env["1 generateEnvironment<br/>environment: TRY weather, site, solar irradiance, soil"] --> init
    init["2 initializeBuildings<br/>buildings: building features of the scenario file"] --> geo
    geo["3 generateBuildings<br/>buildings.thermal: envelope from TEASER/TABULA or non-residential archetypes"] --> dem
    dem["4 generateDemands<br/>buildings.profiles: occupancy, electricity, DHW, internal gains, EV<br/>buildings.thermal: heating and cooling with 5R1C, 7R2C or four elements"] --> dec
    dec["5 designDecentralDevices<br/>energy_systems, optimization.heating_concept"] --> central
    central{"Heat grid or energy hub?"} -- yes --> hub["6 design heat grid and central devices<br/>energy_systems.heating_network, optimization.energy_hub_sizing"]
    central -- no --> clu
    hub --> clu["7 typical periods<br/>time_series: k-medoids clustering"]
    clu --> opt["8 optimizationClusters<br/>optimization.operation with Pyomo"]
    opt --> kpi["9 calculateKPIs<br/>analysis: KPIs, plots, PDF certificate"]
```

To obtain a fully parameterized building model, the [TEASER tool](https://rwth-ebc.github.io/TEASER/main/docs/index.html) 
performs a data enrichment with data from the [TABULA WebTool](https://webtool.building-typology.eu/#bm) 
that provides statistical and normative information about the building stock. 
Finally, the TEASER python package determines the geometry and material properties of the buildings. 
As the TABULA WebTool defines archetypal building properties for type, age class and retrofit level, the 
generated districts are composed of representative buildings, making them ideal 
for representative analyses or scalability studies. The number of occupants within a dwelling is randomly determined, 
but within defined limits (1 to 4 occupants for each flat in multi-family houses and apartment block, 
2-5 occupants in single-family houses and terraced houses), and serves as input data 
for the [richardsonpy tool](https://github.com/RWTH-EBC/richardsonpy) to calculate stochastically the time-resolved occupancy profiles. 
Furthermore, the [Stromspiegel](https://www.stromspiegel.de/fileadmin/ssi/stromspiegel/Downloads/Stromspiegel-2019-web.pdf) 
provides statistical data on annual electricity consumption in German dwellings. Annual consumption
is assigned to each dwelling with a possible standard deviation of 10%, upon which the time-resolved electricity profile is
created using the stochastic profile generator richardsonpy again. The electricity and occupancy
profiles serve as input for a time-resolved internal gain calculation. Additionally, the occupancy
profiles are needed for domestic hot water profile generation, for which functions from the
[openDHW tool](https://github.com/RWTH-EBC/OpenDHW) 
are utilized. Finally, the static building data, as well as the time-resolved weather and internal gain data, 
are included in the space heating profile generation. These are computed by means of a 5R1C- or 7R2C-substitution model 
according to VDI 6007-1 using the simplified hourly method.
Non-residential buildings use archetype data and usage profiles of SIA 2024 instead of TABULA and richardsonpy.

Based on the demand profiles, the decentral devices of each building are sized, e.g. heat pumps, boilers, PV,
solar thermal collectors, batteries and thermal energy storages. If buildings are connected to a heat grid or an energy
hub is requested, the heat grid and the central devices are designed as well. The annual time series are then
reduced to typical periods with k-medoids clustering, the operation of all devices is optimized for each typical
period, and the results are evaluated with technical, economic and environmental key performance indicators.

### Package structure

The packages of the districtgenerator follow its workflow. The `Datahandler` runs the steps in this order
and delegates each step to its package:

```
districtgenerator/
├── datahandler.py     # runs the workflow step by step
├── config/            # configuration loaded from .env.CONFIG files
├── environment/       # weather, site conditions, solar irradiance, soil temperature
├── buildings/
│   ├── typology/      # residential, non-residential and mixed-use buildings, SIA 2024
│   ├── thermal/       # thermal building models: 5R1C, 7R2C and four elements
│   └── profiles/      # occupancy, electricity, DHW, internal gains, cars
├── energy_systems/    # technologies, building and central energy systems, heat grid, wind turbines
├── time_series/       # typical periods and time resolution
├── economics/         # annuities and price paths
├── optimization/      # decentral heating concept, central dimensioning and operation
├── analysis/          # KPIs, plots and the certificate
├── file_io/           # saving and loading of profiles and districts
├── utilities/         # paths (DATA_DIR, RESULTS_DIR), logging and helpers without domain knowledge
└── data/              # input data, one subfolder per topic; raw/ holds source data that the code does not read
```

Import the Datahandler with `from districtgenerator import Datahandler`.

### Logging

The districtgenerator reports its progress, warnings and errors with the `logging` module of Python, every module with
its own logger below `districtgenerator`. As a library, it prints nothing unless logging is set up. The quickest way
is `setup_logging`, which the examples also use:

```python
from districtgenerator import Datahandler, setup_logging

setup_logging(level="INFO")                        # console + log file in results/logs
setup_logging(level="DEBUG", log_file="run.log")   # more details, own log file
setup_logging(level="INFO", log_file=False)        # console only
```

```
2026-11-26 16:52:27 - defaults - INFO - Using config: defaults from defaults.py
2026-11-26 16:52:28 - district - INFO - Estimated calculation time for 4 buildings: about 0:01:30.
2026-11-26 16:52:28 - datahandler - INFO - Initialized 4 buildings of scenario 'example_decentral' from ...
2026-11-26 16:52:29 - demand_generation - INFO - Calculating demands of 4 buildings with multiprocessing (4 workers).
Demands:  50%|█████     | 2/4 [00:12<00:12, 6.10s/building, example_decentral_3_TH]
```

* The demand generation and the optimization of the clusters show a progress bar; messages are printed above it.
  With the bar, the messages per building and cluster are logged on `DEBUG` (they are still in the log file with
  `level="DEBUG"`). `progress=False` turns the bars off, then these messages show the progress on `INFO`.

* The console shows the last part of the logger name and colors the messages by level (set the environment variable
  `NO_COLOR` or pass `color=False` to turn this off). The log file contains the full logger name.
* Without `log_file`, a new file `districtgenerator_<date>_<time>.log` is written to the `logs` folder of the results,
  i.e. `districtgenerator/results/logs` or `<project_path>/results/logs`. The results folder is ignored by git.
* Levels: `INFO` shows the progress, `DEBUG` adds details per building, `WARNING` only shows fallbacks and automatic
  corrections, `ERROR` only failed steps such as optimizations that did not terminate.
* `setup_logging` only changes the logger of the districtgenerator, not the logging setup of your application.
  Warnings of the `warnings` module (e.g. deprecations) are written to the log as well.
* Messages of the worker processes of the demand generation are passed to the main process, so they appear in the
  same console and log file.
* The log file stays open until the process ends. `districtgenerator.utilities.log.reset_logging()` closes it, e.g.
  before deleting a temporary result folder on Windows.
* Alternatively, set `DG_LOG_LEVEL` and/or `DG_LOG_FILE` in a `.env.CONFIG` file. The Datahandler then calls
  `setup_logging` itself; a relative `DG_LOG_FILE` is placed in the result folder.

If your application configures `logging` itself, do not call `setup_logging`. Add the logger `districtgenerator` to
your configuration instead, e.g. with `logging.config.dictConfig`:

```python
"loggers": {
    "app": {...},
    "districtgenerator": {"level": "INFO", "handlers": ["console", "file"], "propagate": False},
}
```

To show the progress bars of the districtgenerator in your application, enable them and route the console output of
the logger through tqdm, so that the messages appear above the bars:

```python
import logging
from tqdm.contrib.logging import logging_redirect_tqdm
import districtgenerator

districtgenerator.set_progress(True)
with logging_redirect_tqdm(loggers=[logging.getLogger("app"), logging.getLogger("districtgenerator")]):
    ...
```

## Final output of the DistrictGenerator

DistrictGenerator stores generated profiles and optimization results in the configured [results](https://github.com/RWTH-EBC/districtgenerator/tree/master/districtgenerator/results) 
directory (`districtgenerator/results` by default, or the folder given with `Datahandler(resultPath=...)`).
The directory separates building demand profiles, renewable generation profiles, and optimization results 
so that intermediate results can be reused independently for post-processing or subsequent simulations. The exact 
number of building-specific files depends on the investigated district and the selected configuration.

The time-series file contains the main time-dependent profiles:
- heating: space heating demand
- cooling: space cooling demand
- dhw: domestic hot water demand
- elec: electricity demand for lighting and electric household devices
- gains: internal gains from persons, lighting and electric household devices
- occ: occupancy profile
- EV_carcharging_ondemand: electric vehicle charging profile for on-demand charging behavior

The static file contains values that describe the building or its users but do not vary over time:
- nb_units: number of residential units or non-residential building units
- nb_occ: number of occupants per unit
- heatload: design heating load
- bivalent: heating load at the bivalent temoperature
- ev_capacity: selected ev battery capacities

The generation directory contains renewable generation profiles calculated during device sizing. For decentralized 
systems, DistrictGenerator creates separate files for every building:The PV and solar-thermal profiles are calculated 
using the building's roof area, roof orientation, input technology parameters, and available solar radiation. 

The optimization directory contains the detailed solutions of the energy-system optimization. DistrictGenerator 
reduces the full annual time series to representative periods using k-medoids clustering. 
A separate optimization problem is solved for every representative cluster. Consequently, the result directory 
contains one solution file per cluster. They contain the raw decision-variable values of the optimization model 
depending on the technologies present in the scenario.

Finally, the DistrictGenerator generates a PDF report summarizing the results of the energy-system optimization 
by various key performance indicators.

## Testing

The [tests](https://github.com/RWTH-EBC/districtgenerator/tree/master/tests) folder contains the following tests.
Run them from the repository root, e.g. with `python -m pytest tests`:

- `test_examples.py`: functional test of the examples 1 to 5, which checks the whole chain from data input and
  initialization to the calculated profiles
- `test_results.py`: regression test of the examples 5, 7, 8 and 9 with a fixed random seed. Demand profiles,
  residual loads and KPIs are compared with the reference results in `tests/results_data/reference`. After an
  intended change of the results, run it with the environment variable `UPDATE_REFERENCE_RESULTS=1` to replace the
  reference files and check the changes with `git diff` before committing them. The optimization results depend on
  the solver and its version.
- `test_structure.py`: imports of all modules, the thermal model registry and shared helpers
- `test_heating_concept.py`: selection of the cheapest heating concept, solved with HiGHS
- `test_operation_devices.py`: completeness of the device integration in the operation optimization model
  (the model is built but not solved)
- `test_time_series.py`: k-medoids clustering and the mapping of the clustered profiles
- `unit_test.py`: single functions such as the change of the time resolution, economic year groups and the
  sizing of building devices, with expected values calculated by hand
- `test_env_config.py`:  checks that the EXAMPLE is up to date and that config files only use known keys
## How to contribute

The documentation and examples should be understandable and the code bug-free. 
As all users have different backgrounds, you may not understand everything or encounter bugs.
If you have questions, want to contribute new features or fix bugs yourself,
please [raise an issue here](https://github.com/RWTH-EBC/districtgenerator/issues/new).

If you wrote a new feature, create a pull request and assign 
a reviewer before merging. Once review is finished, you can merge.

## Authors

* [Joel Schölzel](https://www.ebc.eonerc.rwth-aachen.de/cms/e-on-erc-ebc/das-institut/mitarbeiter/digitale-energie-quartiere/~obome/schoelzel-joel/?allou=1) (corresponding)
* [Carla Wüller](https://www.ebc.eonerc.rwth-aachen.de/cms/e-on-erc-ebc/Das-Institut/Mitarbeiter/Copy-of-Digitale-Energiequartiere/~beoyus/Wueller-Carla/)
* [Rawad Hamze](https://www.ebc.eonerc.rwth-aachen.de/cms/e-on-erc-ebc/Das-Institut/Mitarbeiter/Team6/~birwyf/Hamze-Rawad/)
* [Hannah Görigk](https://www.ebc.eonerc.rwth-aachen.de/cms/e-on-erc-ebc/das-institut/mitarbeiter/copy-of-digitale-energiequartiere/~bhtapd/hannah-goerigk/?allou=1)

## Alumni

* Sarah Henn
* Tobias Beckhölter

## Reference

We presented or applied the library in the following publications:

- S. Henn, J. Schölzel, T. Beckhölter, C.Wüller, R. Hamze, D. Müller. Districtgenerator: Generating building-specific load
  profiles for residential districts. Journal of Open Source Software. https://joss.theoj.org/papers/10.21105/joss.07657

- J. Schölzel, S. Henn, R. Streblow, D. Müller. Evaluation of Energy Sharing on a 
  Local Energy Market Through Comparison of Energy Management Techniques. 36th International 
  Conference on Efficiency, Cost, Optimization, Simulation and Environmental Impact of Energy Systems.
  https://doi.org/10.52202/069564-0307

- J. Schölzel, T. Beckhölter, S. Henn, C.Wüller, R. Streblow, D. Müller.
  Districtgenerator: A Novel Open-Source Webtool to Generate Building-Specific Load 
  Profiles and Evaluate Energy Systems of Residential Districts. 37th International 
  Conference on Efficiency, Cost, Optimization, Simulation and Environmental Impact of 
  Energy Systems.
  
- C. Wüller, J. Schölzel, R. Streblow, D. Müller. Optimizing Local Energy Trading in Residential Neighborhoods:A Price Signal Approach 
  in Local Energy Markets. 37th International Conference on Efficiency, Cost, Optimization, 
  Simulation and Environmental Impact of Energy Systems.

## License

The DistrictGenerator is released by RWTH Aachen University, E.ON Energy
Research Center, Institute for Energy Efficient Buildings and Indoor Climate,
under the [MIT License](https://github.com/RWTH-EBC/districtgenerator/blob/master/docs/about/LICENSE.md).

## Acknowledgements

The districtgenerator has been developed within the public funded project 
"BF2020 Begleitforschung ENERGIEWENDEBAUEN - Modul Quartiere" (promotional reference: 03EWB003B) 
and with financial support by BMWK (German Federal Ministry for Economic Affairs and Climate Action).

<img src="https://www.innovation-beratung-foerderung.de/INNO/Redaktion/DE/Bilder/Titelbilder/titel_foerderlogo_bmwi.jpg?__blob=normal" width="200">
