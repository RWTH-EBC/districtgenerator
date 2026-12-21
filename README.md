![E.ON EBC RWTH Aachen University](./img/EBC_Logo.png)

# DistrictGenerator

[![License](https://pfst.cf2.poecdn.net/base/image/3dd19cb924e60ad5b644e7167dbc3a68b338034fc704d1a411930ff0a6a377e3?pmaid=583321312)](http://doge.mit-license.org)
[![Documentation](https://pfst.cf2.poecdn.net/base/image/4b3673fd6d47a69933d2121fb29c23fe0d6bc42d919f64c04c641d4c20bc33b4?pmaid=583321311)](https://rwth-ebc.github.io/districtgenerator/master/docs/README.html)

DistrictGenerator is a Python-based open-source tool aimed at urban planners, energy suppliers,
housing associations, engineering firms, architectural professionals, and academic/research institutions.
It provides crucial insights into energy demands for the effective design and operation of neighborhood
energy systems. Users can derive actionable measures to harmonize energy supply.

DistrictGenerator maps entire urban building stocks into neighborhood models for automated load profile
calculations and the dimensioning of distributed energy resources. It integrates several open-source
databases and tools such as [TEASER](https://github.com/RWTH-EBC/TEASER) and
[richardsonpy](https://github.com/RWTH-EBC/richardsonpy).

DistrictGenerator is developed at
[RWTH Aachen University, E.ON Energy Research Center, Institute for Energy Efficient Buildings and Indoor Climate](https://www.ebc.eonerc.rwth-aachen.de/cms/~dmzz/E-ON-ERC-EBC/?lidx=1).

---

## General Motivation

In the early stages of neighborhood planning, crucial data such as demand profiles of electricity, heating,
domestic hot water, and occupancy profiles are often not available. The absence of this data hampers
accurate evaluations of energy systems in districts. DistrictGenerator advances the applicability of
sustainable, cross-sectoral neighborhood energy systems, with a specific emphasis on exploiting synergy
potentials among buildings of diverse usage structures through integrated concepts.

Key contributions:

- An open-source tool with minimal input requirements, leveraging default values for temporally resolved
  demand profiles and decentralized heat generator sizing conforming to DIN standards.
- Bottom-up representation of entire urban structures through neighborhood models, enabling sufficiently
  detailed analyses.
- Support for comparing neighborhood concepts quickly (technology selection/penetrations) via fast
  recalculations and KPI-ready outputs.

---

## Getting started

### 1) Install the DistrictGenerator

For the Berlin workflow, use one of the following alternatives. Run commands in a terminal.

**New installation (Windows):**

```bash
git clone --branch Projekt_berlin --single-branch https://github.com/RWTH-EBC/districtgenerator.git districtgenerator_berlin
cd districtgenerator_berlin
py -3.12 -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
python -m pip install -e .
```

**Existing clone:** switch branches in that repository; do not clone another repository inside it.

```bash
git fetch origin
git switch Projekt_berlin
python -m pip install -e .
```

---

### 2) Getting started: Berlin Heat Cadastre (Berliner Wärmekataster)

This section describes the workflow for the **Berlin project branch** and the required input data handling.

#### 2.1 Run the Berlin district

From the repository root, run:

```bash
python -m examples.run_file_Berlin
```

The [run file](examples/run_file_Berlin.py) uses `district_id="waermschoen_1"` and
`.env.CONFIG.BERLIN`. Put your `waermschoen_1.csv` and the corresponding
solar-potential CSV in `districtgenerator/data/scenarios/`. Set `heat_map_berlin=True`
for raw heat-cadastre data. The script generates new profiles, designs the heating
network and energy hub, optimizes operation, and exports KPIs and a PDF to
`districtgenerator/results/`. The configuration uses the open-source HiGHS solver,
installed with the package. The annual calculation can take several minutes.
Large multifamily buildings can take much longer because household profiles are
simulated separately for every apartment; the printed runtime estimate is approximate.

#### 2.2 Use your own district

Place `<district_id>.csv` in `districtgenerator/data/scenarios/` and change
`district_id` in the run file (for example to `waermschoen_1`). Input filenames must
match exactly. Mapped `_dg.csv` and `_wkb.csv` files are generated automatically.

For a small synthetic example, set `district_id="berlin_reference"` in the same
run file. Its building CSV, solar-potential CSV and geometry JSON are in
`districtgenerator/data/scenarios/`.

#### 2.3 Minimum manual required input data (Berlin: scenario CSV vs. WKB export CSV)

To generate a district, you must provide building information. For the Berlin workflow there are **two valid ways**
to provide inputs:

**Option A — Provide a DistrictGenerator scenario CSV directly**  
Create a single scenario CSV that contains (at minimum) the required fields listed under
“Minimum manual required input data” below.

**Option B — Export from the Berlin heat cadastre and map to DistrictGenerator scenario format**  
Export the heat cadastre data to CSV and ensure it contains at least the fields listed below. 
If you only have a GeoPackage, install the optional conversion dependencies and use
[the converter](districtgenerator/functions/gpgk_to_csv.py):

```bash
python -m pip install -e ".[geo]"
python -m districtgenerator.functions.gpgk_to_csv path/to/export.gpkg --layer layer_name --output districtgenerator/data/scenarios/waermschoen_1.csv
```

Use the heat-cadastre **point layer**. The converter preserves attributes, transforms
coordinates to EPSG:25833 and writes a comma-separated raw CSV. It does not perform
the building mapping. Existing output files are not overwritten.

Depending on which option you use, set the variable in the Berlin run file:

- In `examples/run_file_Berlin.py`, set:
  - `heat_map_berlin = True` if you start from heat cadastre export + mapping
  - `heat_map_berlin = False` if you already provide a ready-to-run DistrictGenerator scenario CSV

Raw cadastre CSVs may use commas or semicolons. Finished DistrictGenerator scenarios
must use semicolons and lowercase column names such as `building`, `year` and
`retrofit`. Do not manually rename `building_type_simplified` to `building` or pass
`GMH` directly as a DistrictGenerator building type: the Berlin mapper uses
`iwu_class` and converts `GMH` to `MFH`.

#### 2.4 Required minimum inputs for heat cadastre export (must exist for mapping)

If you use **Option B**, the Wärmekataster CSV must contain at least these columns (names as used in the mapping code):

- `x` (coordinate, EPSG:25833)
- `y` (coordinate, EPSG:25833)
- `alkis_id`
- `heat_relevance` (must be `wärmerelevant`)
- `iwu_class` (used to derive building type)
- `construction_year`
- `renovation_state_simulated`
- `gross_floor_area`
- `number_floors`
- `heating_system`

The `heating_system` column must contain one of the following values:

| Value in Wärmekataster CSV              | Meaning                                                                  |
|-----------------------------------------|-------------------------------------------------------------------------|
| `Gaskessel`                             | Gas boiler                                                                       |
| `Fernwärme`                             | External/existing district heating supply; no local heat network or Energy Hub is designed |
| `Blockheizkraftwerk`                    | Combined heat and power unit                                                     |
| `Wärmepumpe`                            | Heat pump                                                                        |
| `Biomassekessel`                        | Biomass boiler (pellets)                                                         |
| `Ölkessel`                              | Oil boiler                                                                       |
| `Wasserstoffkessel`                     | Hydrogen boiler                                                                  |
| `Nachtspeicherheizung`                  | Night storage heater, modelled as direct electric heating (`EH`); storage/night charging is not modelled |
| `opt`                                   | Optimize the building heating system from all allowed decentralized technologies |
| `opt_geg`                               | Optimize using the GEG-compatible technology set                                 |
| `HP,BBOI`  | Optimize using only the listed decentralized technologies                        |
| `heat_grid`                             | Local modeled heat network; pipes and the Energy Hub are designed by the tool    |

Notes (based on mapping checks/logic):
- Buildings are filtered out if values are missing/invalid or if:
  - `gross_floor_area` is missing/≤0 or > `wkb_max_gross_floor_area` (default 25000 m², set in `DesignBuildingConfig`)
  - `heat_relevance` is not `wärmerelevant`
  - `renovation_state_simulated` is not one of: `unsaniert`, `teilsaniert`, `vollsaniert`, `saniert`
- If `construction_year` is missing/unparseable, the building is kept with the default year 1980 and a message is printed.

The mapping also converts EPSG:25833 coordinates to a local coordinate system (`x_local`, `y_local`).

### Solar potential input (Berlin: Solarkataster)

In addition, the workflow can consider **solar potential data** from the Berlin **Solar cadastrer**.
To enable this, provide an additional CSV file containing (at minimum) the following columns:
- `uuid`
- `richtung` (roof orientation / azimuth)
- `neigung` (roof tilt)
- `dachtyp` (roof type)
- `modanetto` (net usable module area)

**File naming convention:**  
Use a semicolon-separated file named like the scenario, with the suffix:
- `<scenario_name>_pv_stc_potential.csv`

`uuid` must match the buildings' `alkis_id`. This file takes precedence over the
city-wide `pv_geeignete_dachflaechen.csv`, which is used as a fallback.
If neither exists, the tool warns and uses zero PV/solar-thermal generation.

---

### Minimum manual required input data (DistrictGenerator scenario CSV)

The minimal input data set follows the [TABULA archetype approach](https://webtool.building-typology.eu/#bm).
Provide a scenario CSV (e.g., based on the template) with one row per building.

**Required/used columns in a DistrictGenerator scenario CSV (project-wide):**

- `id`: unique building ID (Berlin mapping uses the `alkis_id` string)
- `building`: building type code  
  Residential: `SFH`, `TH`, `MFH`, `AB`

  Non-residential (IWU NWG / MN mapping → DistrictGenerator code):
  - `NWG_TYP_A` — Office / administration / public administration building (*Büro-, Verwaltungs- oder Amtsgebäude*) → `OB`
  - `NWG_TYP_B` — Research and higher-education building (*Gebäude für Forschung und Hochschullehre*) → `UNI`
  - `NWG_TYP_C` — Healthcare and nursing building (*Gebäude für Gesundheit und Pflege*) → `HOSPITAL`
  - `NWG_TYP_D` — School / daycare / other care building (*Schule, Kindertagesstätte und sonstiges Betreuungsgebäude*) → `SC`
  - `NWG_TYP_E` — Culture and leisure building (*Gebäude für Kultur und Freizeit*) → `CULTURE`
  - `NWG_TYP_F` — Sports building (*Sportgebäude*) → `SPORT`
  - `NWG_TYP_G` — Accommodation / gastronomy / catering building (*Beherbergungs- oder Unterbringungsgebäude, Gastronomie oder Verpflegung*) → `RE`
  - `NWG_TYP_H` — Production / workshop / warehouse / operations building (*Produktions-, Werkstatt-, Lager- oder Betriebsgebäude*) → `WORKSHOP`
  - `NWG_TYP_I` — Retail/commercial building (*Handelsgebäude*) → `RETAIL`
  - `NWG_TYP_J` — Technical supply/disposal building incl. transport-related building (*Technikgebäude (Ver- und Entsorgung) inkl. Verkehrsgebäude*) → `-` (not mapped)
  - `NWG_TYP_K` — Transport building (*Verkehrsgebäude*) → `-` (not mapped)
  - `NWG_TYP_son` — Other non-residential buildings (*sonstige Nichtwohngebäude*) → `-` (not mapped)

  Mixed use (IWU `MN_*` → DistrictGenerator code):
  - `MN_TYP_A` — Mixed-use building with residential use (*Gemischt genutztes Gebäude mit Wohnen*) → `RETAIL+MFH`
  - `MN_TYP_B` — Residential building with community facilities (*Wohngebäude mit Gemeinbedarf*) → `MFH`
  - `MN_TYP_C` — Residential building with retail and services (*Wohngebäude mit Handel und Dienstleistungen*) → `MFH+RETAIL`
  - `MN_TYP_D` — Residential building with commerce and industry (*Wohngebäude mit Gewerbe und Industrie*) → `MFH+WORKSHOP`
- `year`: construction year (YYYY)
- `construction_type`: thermal mass category (`0` = light, `1` = medium, `2` = heavy)
- `retrofit`: retrofit state (`0` existing, `1` usual refurbishment, `2` advanced refurbishment)
- `area`: reference floor area in m²
- `night_setback`: (`0` no night setback, `1` with night setback)
- `heater`: heat generator / supply concept (project values)
  - `HP` — Heat pump (typically electric-driven)
  - `EH` — Electric heater / electric boiler (direct electric heating)
  - `CHP` — Combined heat and power unit (cogeneration: heat + electricity)
  - `FC` — Fuel cell CHP (fuel-cell-based combined heat and power)
  - `BOI` — Boiler (generic; usually gas/oil depending on scenario assumptions)
  - `STC` — Solar thermal collectors (typically as DHW/space-heating support)
  - `heat_grid` — Local modeled heat network; pipes and the Energy Hub are designed by the tool
  - `DH` — External/existing district heating supply (Fernwärme), without local heat-network or Energy Hub design
  - `BBOI` — Biomass boiler
  - `OBOI` — Oil boiler
  - `H2BOI` — Hydrogen boiler
  - `opt` — “Optimized” retrofit/system configuration (generic optimization preset used in the Berlin workflow)
  - `opt_geg` — Optimization preset aligned with GEG requirements (German Buildings Energy Act)
  - List of multiple heat generators (e.g. `HP, EH`) — User-defined/custom optimization preset 
- `cooling`: active cooling (`0` disabled, `1` enabled)
- `EV`: electric vehicle share (0..1)
- `f_TES`: thermal energy storage size in liters per kW heating capacity
- `f_BAT`: battery size in Wh per W of PV power (Wh/W_PV)
- `f_PV1`: fraction of roof area for PV at gamma
- `f_PV2`: fraction of roof area for PV at gamma + 180°
- `f_STC`: fraction of roof area for solar thermal collectors
- `gamma_PV`: azimuth angle in degrees (0° = south-facing)
- `ev_charging`: EV charging behavior (`bidirectional`, `on_demand`, `intelligent`)

For a finished scenario, use the supplied `example_central.csv` as a column template.

---

## Additional input data

Further default data is located in the repository under `districtgenerator/data`.

The project uses a **central [config.py](districtgenerator/data_handling/config.py)** where the main parameters of the workflow are defined in one place
(e.g., paths, scenario settings, dataset switches, time resolution, weather/TRY selection, etc.).

For scenario-specific adjustments (e.g., Berlin), you can override selected values via an environment file:
 [.env.CONFIG.BERLIN](districtgenerator/data/.env.CONFIG.BERLIN) 

This allows you to keep a stable baseline in `config.py` while adapting parameters per scenario without changing code.


---

## Structure of the DistrictGenerator

![Library Structure](img/Struktur_Quartiersgenerator.png)

---

## Workflow of the DistrictGenerator

DistrictGenerator integrates multiple open-source tools and databases. The workflow:

- User provides minimum building inputs (type, year, retrofit level, floor area, etc.)
- Optionally adjust site, time resolution, and TRY weather year
- [TEASER](https://rwth-ebc.github.io/TEASER/main/docs/index.html) enriches archetype properties using the
  [TABULA WebTool](https://webtool.building-typology.eu/#bm) and derives geometry/material properties
- Occupancy is generated stochastically using [richardsonpy](https://github.com/RWTH-EBC/richardsonpy)
- Electricity demand uses statistical benchmarks (e.g., Stromspiegel) and stochastic profiling
- DHW profiles use functions from [pyCity](https://github.com/RWTH-EBC/pyCity/tree/master)
- Space heating is computed using a 5R1C model according to DIN EN ISO 13790:2008-09 (simplified hourly method)

![Workflow](img/Workflow_DistrictGenerator.png)

---

## Final output of the DistrictGenerator

Output: time-resolved demand profiles (CSV) per building:

- `heat`: space heating demand
- `dhw`: domestic hot water demand
- `elec`: electricity demand (lighting + appliances)
- `gains`: internal gains (persons + lighting + appliances)
- `occ`: occupancy profile

Outputs are stored in the [`demands`](districtgenerator/results/demands) folder (unit: Watt)
Additionally a xlsx-file with KPIs and the "Quartiersenergieausweis" is stored in the 
[`results`](districtgenerator/results) folder.


---

## Running examples for functional testing

Functional tests are located in the `tests` folder and run end-to-end example pipelines.

See:
https://github.com/RWTH-EBC/districtgenerator/tree/JOSS_submission/tests

---

## How to contribute

If you have questions, want to contribute features, or fix bugs, please open an issue:
https://github.com/RWTH-EBC/districtgenerator/issues/new

For code contributions, create a pull request and assign a reviewer before merging.

---

## Authors

* [Joel Schölzel](https://www.ebc.eonerc.rwth-aachen.de/cms/e-on-erc-ebc/das-institut/mitarbeiter/digitale-energie-quartiere/~obome/schoelzel-joel/?allou=1) (corresponding)
* [Tobias Beckhölter](https://www.ebc.eonerc.rwth-aachen.de/cms/E-ON-ERC-EBC/Das-Institut/Mitarbeiter/Team6/~scaj/Beckhoelter-Tobias/)
* [Carla Wüller](https://www.ebc.eonerc.rwth-aachen.de/cms/E-ON-ERC-EBC/Das-Institut/Mitarbeiter/Digitale-Energie-Quartiere/~beoyus/Wueller-Carla/)
* [Rawad Hamze](https://www.ebc.eonerc.rwth-aachen.de/cms/e-on-erc-ebc/das-institut/mitarbeiter/team6/~birwyf/hamze-rawad/?lidx=1)

## Alumni

* Sarah Henn

---

## Reference

- J. Schölzel, S. Henn, R. Streblow, D. Müller. Evaluation of Energy Sharing on a Local Energy Market Through Comparison
  of Energy Management Techniques. 36th International Conference on Efficiency, Cost, Optimization, Simulation and
  Environmental Impact of Energy Systems. https://doi.org/10.52202/069564-0307

- J. Schölzel, T. Beckhölter, S. Henn, C. Wüller, R. Streblow, D. Müller. Districtgenerator: A Novel Open-Source Webtool
  to Generate Building-Specific Load Profiles and Evaluate Energy Systems of Residential Districts. 37th International
  Conference on Efficiency, Cost, Optimization, Simulation and Environmental Impact of Energy Systems.

- C. Wüller, J. Schölzel, R. Streblow, D. Müller. Optimizing Local Energy Trading in Residential Neighborhoods:
  A Price Signal Approach in Local Energy Markets. 37th International Conference on Efficiency, Cost, Optimization,
  Simulation and Environmental Impact of Energy Systems.

---

## License

DistrictGenerator is released under the [MIT License](docs/about/LICENSE.md).

---

## Acknowledgements

DistrictGenerator was developed within the publicly funded project
“BF2020 Begleitforschung ENERGIEWENDEBAUEN - Modul Quartiere” (promotional reference: 03EWB003B)
and with financial support by BMWK (German Federal Ministry for Economic Affairs and Climate Action).

<img src="https://www.innovation-beratung-foerderung.de/INNO/Redaktion/DE/Bilder/Titelbilder/titel_foerderlogo_bmwi.jpg?__blob=normal" width="200">
