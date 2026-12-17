# Version History

## Unreleased

- Heating setpoint mode (#192, changes results of residential buildings): new config parameter
  `HEATING_SETPOINT_MODE`. The default `fixed` uses `T_set_min` and `T_set_min_night` of the config (20 / 18 °C) for
  all residential buildings, as a norm calculation. `envelope` keeps the setpoint from H'T of the envelope (UBA 2022,
  see below) for the operation, and the heating curve follows the setpoint of the directly heated rooms (18 to
  22 °C) instead of 20 °C. In both modes, the design heat load uses `T_set_min` and the night setback is
  `T_set_min - T_set_min_night` of the config (2 K by default; previously 3 K in `envelope`). H'T (`H_T_spec`) is
  calculated in both modes. Unrenovated residential buildings now heat to 20 instead of about 17 to 18.5 °C by
  default; `HEATING_SETPOINT_MODE=envelope` with `T_SET_MIN_NIGHT=17` gives the previous setpoints
- Fix (#195, changes results): the daily DHW volume follows the number of occupants again, not the annual mean of
  the occupancy profile (since #141 about 30 % too low, as the volume per person already includes absences). The
  occupancy profile still shapes the timing of the draw-offs
- Partial retrofit of residential buildings (#181): optional scenario columns `retrofit_wall`, `retrofit_window`,
  `retrofit_roof` and `retrofit_floor` set the retrofit level of one envelope component; `partial_retrofit = 1` draws
  one to three retrofitted components according to IWU (2018), Tables 63 and 64, reproducible with `RANDOM_SEED`.
  `retrofit` is the lowest level of the envelope and sets the heating curve; the validation rejects component levels
  below `retrofit` and four component columns that are all above `retrofit`.
  The 5R1C and 7R2C envelopes take the TABULA construction of each component (new argument
  `component_construction_data`); the resolved levels are stored in `buildingFeatures`. Scenarios without the new
  columns give the same results as before
- Heating setpoint of residential buildings from H'T (#181, changes results): the setpoint of the directly heated
  rooms (18 to 22 °C) and the share of indirectly heated rooms follow the specific transmission heat loss H'T of the
  whole envelope as proposed by UBA (2022), instead of the U-value of the outer wall. H'T includes the floor with
  F_x = 0.8 (DIN/TS 18599-2, Table 6) and a thermal bridge surcharge of 0.05 W/(m²K). Partial retrofits of any
  component now raise the setpoint. New module `buildings/thermal/occupant_setpoint.py`
- Fix: the share of indirectly heated rooms used the building type of the first building of the TEASER project
  (`prj.buildings[0]`) for all residential buildings; it now uses the type of each building
- Fix (#181, changes results): where TEASER age groups overlap (retrofitted outer walls of single family houses
  built in 2010, retrofitted roofs built in 2009), the 5R1C and 7R2C envelopes appended the layers of both TABULA
  elements. They now take the first match like TEASER and log a warning if no element matches
- 5R1C floor towards the ground (#181, changes results of the 5R1C model, including all non-residential
  buildings): temperature correction factor
  F_x = 0.8 (DIN/TS 18599-2, Table 6, footnote a) instead of 1. The former formula after ISO 13370 used identical
  constants in numerator and denominator. The design heat load (DIN/TS 12831-1) and the 7R2C model are unchanged
- Design heat load at the design indoor temperature (#181, changes results): `calcHeatLoad` (design, bivalent and
  heat limit) uses `T_set_min` of the config (20 °C, DIN/TS 12831-1, Table 32) instead of the occupant setpoint;
  the heat load of unrenovated residential buildings rises by about 10 %
- Scenario files: spaces around the delimiters (e.g. columns aligned in an editor) and a UTF-8 BOM are ignored;
  before, padded column names were not recognized
- Partial retrofit of residential buildings (#181): optional scenario columns `retrofit_wall`, `retrofit_window`,
  `retrofit_roof` and `retrofit_floor` set the retrofit level of one envelope component; `partial_retrofit = 1` draws
  one to three retrofitted components according to IWU (2018), Tables 63 and 64, reproducible with `RANDOM_SEED`.
  `retrofit` is the lowest level of the envelope and sets the heating curve; the validation rejects component levels
  below `retrofit` and four component columns that are all above `retrofit`.
  The 5R1C and 7R2C envelopes take the TABULA construction of each component (new argument
  `component_construction_data`); the resolved levels are stored in `buildingFeatures`. Scenarios without the new
  columns give the same results as before
- Heating setpoint of residential buildings from H'T (#181, changes results): the setpoint of the directly heated
  rooms (18 to 22 °C) and the share of indirectly heated rooms follow the specific transmission heat loss H'T of the
  whole envelope as proposed by UBA (2022), instead of the U-value of the outer wall. H'T includes the floor with
  F_x = 0.8 (DIN/TS 18599-2, Table 6) and a thermal bridge surcharge of 0.05 W/(m²K). Partial retrofits of any
  component now raise the setpoint. New module `buildings/thermal/occupant_setpoint.py`
- Fix: the share of indirectly heated rooms used the building type of the first building of the TEASER project
  (`prj.buildings[0]`) for all residential buildings; it now uses the type of each building
- Fix (#181, changes results): where TEASER age groups overlap (retrofitted outer walls of single family houses
  built in 2010, retrofitted roofs built in 2009), the 5R1C and 7R2C envelopes appended the layers of both TABULA
  elements. They now take the first match like TEASER and log a warning if no element matches
- 5R1C floor towards the ground (#181, changes results of the 5R1C model, including all non-residential
  buildings): temperature correction factor
  F_x = 0.8 (DIN/TS 18599-2, Table 6, footnote a) instead of 1. The former formula after ISO 13370 used identical
  constants in numerator and denominator. The design heat load (DIN/TS 12831-1) and the 7R2C model are unchanged
- Design heat load at the design indoor temperature (#181, changes results): `calcHeatLoad` (design, bivalent and
  heat limit) uses `T_set_min` of the config (20 °C, DIN/TS 12831-1, Table 32) instead of the occupant setpoint;
  the heat load of unrenovated residential buildings rises by about 10 %
- Scenario files: spaces around the delimiters (e.g. columns aligned in an editor) and a UTF-8 BOM are ignored;
  before, padded column names were not recognized
- requirements: removed unused `setuptools`, `seaborn`, `geopy`, `xlsxwriter`; added `holidays` (imported in
  `environment/site.py`, so far only installed via OpenDHW); minimum versions `numpy>=1.26`, `pandas>=2.0`;
  `openpyxl~=3.1` instead of an exact version
- aix-heat-dev (compas): new config parameter `PIPE_SIZE_FALLBACK`: the simple thermal network uses the largest
  pipe of the catalogue with a warning if the required nominal diameter is larger (default `False`: error)
- aix-heat-dev (compas): legacy config parameters `USE_SCENARIO_U_VALUES` (U-values of the scenario replace the
  TABULA values) and `CALC_INSULATION_THICKNESS` (5R1C), both `False` by default
- aix-heat-dev (compas): new config parameter `PV_ROOF_SEGMENTS` places PV on the roof segments of the scenario
  (net areas, whole modules per segment, own tilt and azimuth); the column `f_PV` is used as `f_PV1` with
  `f_PV2 = 0`. New module `energy_systems/roof_pv.py`
- aix-heat-dev (compas), `PV_ROOF_SEGMENTS`: the solar thermal generation is calculated on the roof segments (STC
  area of `f_STC` split over the segments by module area) instead of the TABULA roof; for buildings without usable
  segments the standard PV generation is scaled to the area of the whole modules. Generation / area now gives the
  specific yield of PV and STC for all buildings (changes results with `PV_ROOF_SEGMENTS=True` only)
- aix-heat-dev (compas): `generateDistrictComplete`/`generateDemands` accept `allow_hybrid` (load buildings whose
  files are already saved, calculate the others) and `user_profiles_path` (take the user profiles of residential
  buildings from a base run, matched by `gmlId`). New module `file_io/profile_reuse.py`
- aix-heat-dev (compas): scenario column `f_PV` accepted instead of `f_PV1`/`f_PV2`, roof segment columns
  (`roofShape`, `cardinalDirection`, `roofInclination`, `surfaceAreaSuitableForSolarPV`) and legacy U-value columns
  are known; unusable roof segments only warn. New module `buildings/roof_segments.py`
- aix-heat-dev (compas): new config parameter `GEOMETRY_SEED_FROM_GML_ID` draws the geometry of residential buildings
  from the `gmlId`, independent of `RANDOM_SEED` (default `False`)
- Optional scenario columns `number_of_floors`, `height`, `nb_flats` and `nb_occ` (e.g. from 3D city models): given
  values are used for the residential geometry and the users, missing values keep the estimates, invalid or
  inconsistent values are logged and replaced by the estimate (`nb_occ` not matching `nb_flats`: 2 occupants per flat).
  New module `buildings/building_data.py`, new parameters `Users(nb_flats=..., nb_occ=...)`
- New config parameters for the profile files: `PROFILE_NAMES=short` names buildings and their files `<id>_<type>`
  (e.g. `0_SFH_timeseries.csv`, generation profiles `0_SFH_generationPV.csv`) instead of
  `<scenario>_<id>_<type>` and `decentralPV_<name>.csv`; `COMPRESS_PROFILES=True` writes demand time series and
  generation profiles gzip-compressed (`*.csv.gz`); `SAVE_MINUTELY_PROFILES=False` skips the minutely DHW profile.
  Defaults keep the previous behaviour.
- Loading of profiles accepts `*.csv` and `*.csv.gz` (compressed preferred) and works without the minutely DHW profile
- All demand time series are saved with 3 decimals (heating and cooling were already rounded)
- A `gmlId` column of the scenario file is allowed and copied into `<name>_static.csv`
- New config parameter `DHW_DESIGN=envelope`: DHW design load from the specific DHW power per building type
  (`dhwpower`) instead of the minutely DHW profile (default `minutely`)
- New value `PARALLELIZATION=none`: the demands of the buildings are calculated one after another in the calling
  process, without process or thread pool (e.g. if the application already runs several districts in parallel
  processes, which must not be nested, or for debugging)
- Logging: all messages of the package use the `logging` module instead of `print()`; the package only adds a
  `NullHandler` and prints nothing unless logging is set up
- New `districtgenerator.setup_logging(level, log_file)` for colored console output and a log file (by default
  `<result folder>/logs/districtgenerator_<date>_<time>.log`); the examples call it with `level="INFO"`
- Progress bars (tqdm, new dependency) for the demand generation (threading and multiprocessing) and the optimization
  of the clusters; enabled by `setup_logging` or `districtgenerator.set_progress(True)`, then the messages per building
  and cluster are logged on `DEBUG`
- `utilities.log.reset_logging()` removes the handlers of `setup_logging` and closes the log file
- New config parameters `DG_LOG_LEVEL` and `DG_LOG_FILE`: if set, the Datahandler sets up logging itself
- Log messages of worker processes (demand generation, flats) are collected in the main process
- Messages are mapped to levels: progress `INFO`, details per building `DEBUG`, fallbacks and corrections `WARNING`,
  failed optimizations `ERROR`
- `districtgenerator/data` separates user inputs from reference data: `data/config` moved to `data/inputs/configs`,
  `data/scenarios` to `data/inputs/scenarios`; `site`, `weather`, `buildings`, `energy_systems` and `report` moved to
  `data/reference`
- **Breaking:** the code package `districtgenerator.config` is renamed to `districtgenerator.settings` and
  `settings.py` to `defaults.py`, so it can no longer be confused with the user folder `data/inputs/configs`.
  Update imports, e.g. `from districtgenerator.settings.defaults import load_global_config`; the template is
  regenerated with `python -m districtgenerator.settings.generate_env_example`
- New paths in `utilities.paths`: `INPUTS_DIR`, `CONFIGS_DIR`, `SCENARIOS_DIR`, `REFERENCE_DIR`
- New `Datahandler(project_path=...)` for an own project folder with `configs`, `scenarios` and `results`, e.g. when
  the package is installed with pip; relative config names are searched in the project first, then in the package
- New example `e11_own_project.py` for working with an own project folder
- New `Datahandler(demands_path=..., generation_path=...)` for own folders of the demand and generation profiles;
  by default they stay `<result folder>/demands` and `<result folder>/generation`
- New `Datahandler(global_config=...)` to pass an already loaded (and possibly changed) configuration instead of
  reading the config file again
- `load_global_config` accepts `config_dirs` with the folders in which a relative config name is searched
- Renamed `tabula_test.csv` to `example_tabula.csv`; removed the ineffective `data/scenarios/.gitignore`
- `.gitignore`: own files in `data/inputs` are ignored, only the shipped examples are tracked

## v1.0.1

- Added project description, project links and classifiers for PyPI
- Fixed relative links in README for display on PyPI

## v1.0.0

### Restructuring

- Restructured the package by scientific workflow: `environment`, `buildings`, `energy_systems`, `time_series`,
  `economics`, `optimization`, `analysis`, `file_io`, `config` and `utilities` replace `classes`, `functions` and
  `data_handling`
- Removed the old packages `classes`, `functions` and `data_handling` without aliases; imports and pickled districts
  with old module paths have to be updated
- Lean `Datahandler` that delegates each workflow step to its package; its public methods are unchanged
- One thermal model registry, one demand worker for threads and processes, one annuity implementation
- Split the certificate generator into submodules
- Input data in `districtgenerator/data` sorted into subfolders by topic (`config`, `scenarios`, `site`, `weather`,
  `buildings`, `energy_systems`, `report`); source data that is not read at runtime moved to `data/raw`
- Input and result paths centralized in `utilities.paths` (`DATA_DIR`, `RESULTS_DIR`); the Datahandler parameters
  `filePath` and `srcPath` are deprecated and ignored
- The example configuration uses the open-source solver HiGHS instead of Gurobi
- Fixed the averaging of the CO2 tax, the cooling losses of the heat grid and the wind generation
- Fixed the paths to the wind turbine power curves and the heat pump COP file after the data restructuring
- Regression tests of the example results, structure tests and further unit tests
- Updated documentation: workflow diagram, examples 7 to 10 and tests

### Building models and thermal calculation

- New building model 7R2C according to VDI 6007-1; the former `envelope.py` was renamed to the 5R1C envelope
- New building model FourElements, which inherits from the 7R2C envelope
- Heating curve per building in the 5R1C and 7R2C envelopes, used for the COPs of decentralized heat pumps in the
  operation optimization and the KPIs (#152). Renamed configuration parameters: `HP__enable_measures` to
  `HP__enable_low_temp_measures`, `HP__measures_inv_fix` to `HP__low_temp_measures_inv_fix`;
  `hp_sink_temp_measures_cap` was replaced by `low_temp_measures_supply_nom` / `low_temp_measures_return_nom`
  (50/40 °C)
- Fixed errors in the 5R1C method and in the calculation of the standard heating load (#25)
- Heating set temperature of residential buildings depends on the insulation standard and the user behavior
- Heating period and calendar: `CalendarConfig` (public holidays, start dates, heating period) and
  `consider_heating_period` in the 5R1C calculation
- Cooling load calculation (`calcCoolingLoad`) in the envelope, the 5R1C heating profile and the Datahandler;
  `design_cooling_load` in the operation optimization, the energy systems and the KPIs; postal codes are mapped to
  climate zones (`site_data_with_KLZ.txt`)
- Building geometry: ratio of gross to net floor area added, number of flats in multi-family houses adjusted (#27)

### Building types, occupants and load profiles

- DHW profiles generated with OpenDHW instead of precalculated profiles; the embedded code was later replaced by the
  installable package (OpenDHW >= 0.2.9). Draw-off times are taken from the occupancy profile of the districtgenerator
  (#141). Seasonal set and cold water temperatures (#28)
- New method to determine the number of occupants in residential buildings (#23); household electricity based on a
  probabilistic approach (#31)
- Non-residential buildings: office, school, restaurant and supermarket based on SIA 2024, including lighting and
  electricity simulation; corrected U-values and exterior wall areas; new example e9
- Additional non-residential and mixed-use building types (e.g., hospital, culture, sports, retail, workshop,
  university) with their own data directory
- Electric mobility: several cars per building (`car_segment.json`), charging optimization with availability and
  self-discharge

### Energy systems, heating and cooling networks

- Design of energy devices and a central energy system for the district, wind turbines, and extension of the operation
  optimization by the EnergyHub
- Decentralized DHW heating: electric instantaneous water heater (`EH_DHW`, `dhw_heater = 1`) and DHW storage
  (`TES_DHW`) as decentralized devices; separate energy balances for DHW and space heating; minutely DHW profiles are
  saved
- Optimal selection of decentralized heating concepts (#148): `heater=opt` or a candidate list such as
  `opt:[HP,BOI]` selects the cheapest feasible concept
- Heating and cooling networks: empirical sizing, constant temperatures, costs, soil temperature and losses; 2-pipe
  models (4th generation and 5th generation (bidirectional)); pipe data (KMR, PE, PMR)
- Optional calculation with heating curve and time-dependent supply temperature for heating networks:
  `temperature_mode = "constant"` or `"heating_curve"` (supply and return temperature depending on the outdoor
  temperature, per network generation 3G/4G/5G)
- Fixed the network design with building positions
- Cooling option for districts: decentralized chillers or central supply via a second pipe network
- Independent heating and cooling supply (#144): new parameter `cooler` (`CC` = local chiller, `cooling_grid` = network
  cooling). Without it, `heater=heat_grid` uses network cooling, otherwise a local chiller is used
- EnergyHub without heating network and selectable design (#146): a purely electric EnergyHub is possible,
  `DESIGN_ENERGY_HUB=True` creates a hub without heating network, technologies can be enabled individually, and heating
  networks trigger the hub design automatically
- Ground source and air source heat pumps can be combined in the EnergyHub; fixed the cluster length bug

### Optimization and performance

- Optimization and EHDO integration: optimization of the central energy system and the device sizing, examples e7 and
  e8; EHDO was integrated into the districtgenerator
- All optimizations migrated to Pyomo, solver configuration and fix for the abort at `maxTimeLimit`
- Clustering: peaks and sums are preserved; the own k-medoids implementation was replaced by the package tsam, and the
  clustering is performed only once
- Parallelization: demands are calculated in parallel with a choice between multiprocessing and threading and a process
  limit

### Results and evaluation

- Restructured KPI output (#140): `calculate_per_building_kpis`, annual values per year, rounded CSV and xlsx output;
  removed `t_reduction_measures`
- Further KPI changes: `save_KPIs()`, generation and consumption per device, kWp instead of kW, NaN fix for coverage
  ratios, cost calculation adapted to the new configuration
- Certificate / report: certificate generator, multi-year optimization, translations (`report_translations.json`) and
  file name parameter for the webtool

### Data, configuration and infrastructure

- Site and weather data from the postal code: weather data depends on the postal code (examples for 10 cities), old TRY
  data can be selected, runtime forecast, corrected names of the weather stations
- Configuration with pydantic: static parameters are read from the pydantic configuration and the `.env.CONFIG` file
  instead of JSON, with docstrings
- The example CSV can be renamed to a free scenario name, which is used for the output
- Datahandler functions: "load all data", exchangeable weather data, `scenario_path`, progress tracking (JSON) and
  postal code environment
- Installation: `setup.py` reads `requirements.txt` dynamically, installation bugfix
- Examples e1 to e10 restructured (decentralized, central, non-residential, multiple scenarios), `tests/test_examples.py`
  and CI pipeline

## v0.1.2

- 7R2C building modeling according to VDI 6007-1
- Peaks and sums of time series are preserved during clustering
- All optimizations migrated to Pyomo
- Additional heat generators and local heating networks with simplified design and consideration of waste heat
- 2-pipe models for heating networks (4th generation and 5th generation (bidirectional))
- Expansion of the building types to include non-residential buildings (e.g., office buildings, schools, restaurants,
  supermarkets)
- Reworked structure of loading (static) data such as parameters using pydantic
- Enabled the usage of config files (.env) to change (static) parameters
- Renaming of example.csv to a specified scenario name (used for output as well)

## v0.1.1
- Reworked the structure of the library
- Added documentation  
- Added test file for functional testing

## v0.1.0
- Configuration via environment variables, json or local
- Moved to github.com/RWTH-EBC
- Bugfix
