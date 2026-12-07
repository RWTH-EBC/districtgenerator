# Source-side waste heat profiles

The model generates one synthetic year of **hourly heat availability at the
source**. It does not calculate how much heat can be fed into a district
heating network. In particular, there is no transport loss, heat exchanger,
pinch analysis, heat pump integration, storage, dispatch or economic assessment
in this step. The input distance is stored for later use and does not affect
the source profile.

## Run example 3

Run these commands from the repository root with the project environment active.
For a paper mill with 1,000 MWh/a and a distance of 1,000 m:

```powershell
python -m examples.e3_generate_waste_heat_profile --site-type pulp_paper --annual-heat-mwh 1000 --distance-m 1000 --output results/waste_heat_paper
python -m examples.e3_generate_waste_heat_profile --site-type pulp_paper --annual-heat-mwh 1000 --distance-m 1000 --profile-mode typical_industry --output results/waste_heat_paper_typical
```

`--list-types` lists the available source types and size inputs. For every type
the standard size is annual heat **in kWh/a**; `--annual-heat-mwh` is a shortcut
for MWh/a. A positive finite size and a nonnegative finite distance in metres
are required. Other supported size inputs:

| Source type | Alternative size inputs |
| --- | --- |
| `data_center_air`, `data_center_liquid` | `it_power_kw`: electrical IT power in kW at the assumed operating point |
| `wastewater_treatment_effluent` | `effluent_flow_m3_h`: mean treated-effluent flow in m³/h; `population_equivalent`: population equivalent (PE/EW) |
| Other site types | None; enter annual heat directly. A production-capacity regression is not used. |

For a batch, use a UTF-8 CSV with a comma or semicolon as the delimiter.
Use a decimal point in numeric values. `size_input`, `label` and `profile_mode`
are optional; an empty `size_input` means kWh/a. An empty `profile_mode` means
`reference_site`. Each `case` must be unique.

```csv
case,site_type,size,distance_m,size_input,label,profile_mode
paper,pulp_paper,1000000,1000,annual_heat_kwh,Paper mill,reference_site
paper_typical,pulp_paper,1000000,1000,annual_heat_kwh,Paper industry,typical_industry
datacenter,data_center_liquid,500,500,it_power_kw,Water-cooled data centre,
wwtp,wastewater_treatment_effluent,10000,800,population_equivalent,Treated effluent,
```

```powershell
python -m examples.e3_generate_waste_heat_profile --batch cases.csv --output results/waste_heat_batch
python -m examples.e3_generate_waste_heat_profile --demo --output results/waste_heat_demo
```

Each run writes an hourly CSV and a JSON summary, both grouped by case, and
one PNG per case. The CSV has one row per hour and per stream, including
timestamps, thermal power, carrier and both temperatures where known. Empty
temperature cells mean missing data, not 0 °C. The JSON records site and size,
selected template ID, timing mode, annual/peak values, uncharacterized energy and
evidence for the carrier, timing and temperature. Use `--no-plots` to export
only data, or `--library` to use a different prepared PfA JSON. Output files
are not overwritten.

The default calendar is 2045, a non-leap year beginning on Sunday; this is a
calendar convention, not the data year or a forecast. `--year` accepts any
non-leap year supported by Python. All years have 8,760 one-hour steps with
no time-zone shifts, holidays, or separately modelled outages. The plotted
week starts on the first Monday in January. In a normal DistrictGenerator run,
`Datahandler.generateEnvironment()` calls `generateWasteHeatProfiles()`, using
the initialized calendar weekday; see the `WASTE_HEAT_*` options in
[the example configuration](../districtgenerator/data/.env.CONFIG.EXAMPLE).

## Prepare the local data once

Industry profiles use the prepared library
`districtgenerator/data/waste_heat/pfa_profile_library.json`. The offline
library builder reads the following files from
`districtgenerator/data/waste_heat/inputs/`:

| Local filename | Source and role |
| --- | --- |
| `pfa_2025-10-06.xlsx` | [BfEE Platform for Waste Heat (PfA)](https://www.bfee-online.de/pfa), export v1.2 dated 2025-10-06. Reported annual heat, peak and monthly mean power, availability, warm temperature and explanatory text. |
| `pfa_profile_groups.xlsx` | Project's profile-group assignment input. Sheet `_Datenbasis` with `Standort_ID`, `Experiment_Gruppe` and `Profil_WZ_Code`. The workbook maps site keys to profile groups; it is not a source of heat measurements. |
| `dwd_airtemp_mean_1991_2020.asc.gz` | [DWD Climate Data Center](https://opendata.dwd.de/climate_environment/CDC/grids_germany/multi_annual/air_temperature_mean/grids_germany_multi_annual_air_temp_mean_1991_2020_17.asc.gz), annual mean air temperature, 1991–2020, 1 km grid. |
| `plz_geocoord.xlsx` | Local copy of the repository's [shared postcode coordinates](../districtgenerator/data/plz_geocoord.xlsx). |

```powershell
python -m districtgenerator.functions.pfa_profile_library
```

The builder never overwrites an existing library; use `--output` with a
different path to compare versions. It also accepts explicit PfA export,
profile-group workbook and `--dwd-grid` paths for other snapshots. Model runs
read the JSON only. Data centre and wastewater reference models
do not need these inputs. Code and documentation can be versioned without
committing the local data; an exact offline rebuild requires access to the same
input snapshots. The default JSON and raw inputs are ignored by Git.

Library format 2 stores unfilled timing observations separately from the
reconstructed reference-site profiles. Format 1 still works with
`reference_site`. To use `typical_industry` with an existing format-1 library,
rebuild the library with `--output` to a new path and pass it via `--library`
or `WASTE_HEAT_PROFILE_LIBRARY`, or replace the local default with the new file.

The documented snapshot contains 25,893 PfA potential records; the resulting
library has 5,095 site templates with 20,978 positive streams across 31 site
types. The catalogue contains 36 types, so not every catalogue entry has an
empirical profile. These figures describe the input snapshots, not the model
for all future datasets.

The optional industry-classification tool
`python -m districtgenerator.functions.pfa_industries` can use the
`iat_2025-08-07.xlsx` workbook (`Final_Dataset_070825` sheet) for company/address
matches and sector/product hints from the [IAT dataset](https://www.iat.eu/media/forschung_aktuell_2025-09.pdf).
Only unambiguous one-to-one matches are transferred. The official
[WZ 2025 structure](https://www.klassifikationsserver.de/klassService/thyme/variant/wz2025?lang=DE)
(`wz_2025_gliederung.zip`) validates assigned WZ codes. IAT hints are not
official WZ codes. Neither input is required by the standard profile builder:
it already gets the group assignments from the profile-group workbook.

## PfA: sites, carriers and temperatures

**Site identity.** A PfA row is a reported potential, not a whole site.
Complete, normalized company ID, street/house number, postcode and town define
the physical site; different site names do not split the same address. House
number suffixes and explicit number lists can link only within the same address
scope and with a matching specific site name. A missing house number can be
grouped provisionally by site name, subject to those address checks; unresolved
rows keep individual IDs. Raw row identifiers and a distinct key for joining
the profile reference are retained. Multiple streams at one site are never
collapsed into a single average stream.

**Industry group.** The builder joins each profile-reference key to at most
one physical site and uses unambiguous profile-group assignments. Mixed
groups are resolved only when code or wording supports the site type, or
retained under the appropriate broader type. Physical data centre and
wastewater cases are modelled separately. Only finite, positive annual heat
enters the library; unknown carriers or missing temperatures are not a reason
to discard a positive stream. There is no 20% automatic exclusion threshold.

**Carrier.** The rules use the stated stream or explicit carrier first. They
distinguish water, air, flue/process gas, steam, glycol mixtures, thermal oil,
refrigerants, diffuse heat and unclear cases. Where the text supports only an
equipment default, the result is labelled as an assumption: e.g. water for
cooling circuits, refrigeration/condenser or compressor heat recovery, and
a common CHP hot-water circuit; air for dryer exhaust; flue gas for boiler or
furnace exhaust. These defaults do not override a conflicting explicit
carrier. A combined report is not split into steam, water or flue gas without
separate evidence for its streams.

**Warm temperature.** The standard library uses the original reported PfA
mean temperature, constant in all hours. The broad filter (above absolute
zero, at most 2,000 °C) is only a data check. It is not a thermodynamic
feasibility test. The reported temperature band is not a time series. The
standalone PfA classification tool can also record documented measurements
and optional temperature bands, which are not part of the default library.

**Lower temperature.** The PfA field is a *heat-balance reference*, not a
measured or technically allowable outlet. Its priority is:

1. Use an explicit matching numeric reference, or subtract an explicit
   temperature difference from the original warm PfA mean.
2. For a compatible water-stream report, infer the reference from the
   reported thermal power and flow using 1.16 kWh/(m³·K) for water.
   The reported operating hours, power and heat must agree within 2%, and
   the warm temperature in the description must match within 0.1 K.
   A directly stated water flow alone can be retained without a reference.
3. If the reference is absent or only "ambient" is stated, use the DWD
   annual mean at the **source postcode**, provided the carrier is known,
   the postcode/raster cell resolves, and the value is below the warm
   temperature. One fixed value is used, never hourly weather. An explicit
   but ambiguous, implausible or unanchored report is not replaced by weather.

For a reported site with incompatible postcodes or no valid raster sample,
the weather fallback remains open. The PfA baseline may differ from the DWD
assumption; the latter is documented as a model reference, not proof of how
the reporter calculated their potential. A stream is tagged as
characterized only if the carrier is known and the model has usable
temperature arrays with the warm value above the lower value in active hours.

## Industry: annual heat to hourly profile

`--profile-mode` (or `WASTE_HEAT_PROFILE_MODE` in the project configuration)
selects `reference_site` (default) or `typical_industry`. This choice applies
only to PfA-based site types. In a typical profile, annual heat, distance and
source family are still entered in the same way. The distance remains unused
at this stage.

### PfA reference site (`reference_site`)

1. **Choose a template.** Use the same site type. If any templates contain
   thermally characterized heat, rank only those templates. Choose the
   smallest absolute log difference between reported and requested annual
   heat. Break ties by larger characterized heat share, then site ID.
2. **Preserve the stream shares.** Multiply each stream's annual heat by
   target heat / total template heat. Temperatures and the carrier are not
   scaled. Only one template is selected; no survey average is constructed.
3. **Distribute heat over months.** Treat each PfA monthly mean power times
   the number of calendar hours in that month as a relative energy weight.
   A valid zero remains zero; missing or negative individual months use the
   mean of valid months. Without any positive monthly signal the relative
   means are all set to one. This is a reconstruction assumption; the PfA
   inputs are not measured hourly time series.
4. **Distribute each month over active hours.** Use the numeric daily
   operating duration and the stated weekend availability first. Parsed
   5/7-day operating patterns can fill blanks; otherwise assume 24 h/day,
   seven days/week. Where timing fields disagree, the timing basis records
   the conflict and the structured weekend field takes precedence. Five days
   means Monday to Friday. Up to 16 daily hours start at 06:00; longer
   durations start at midnight. A fraction of the last hour is a fractional
   operating weight. There is no inferred seasonal change in shift start.
5. **Normalize to the target.** For each stream, scale the complete annual
   series so that its sum times 1 h is exactly the prescribed annual heat.
   The reported maximum power, scaled with the same energy factor, flags
   exceedances above a 2% tolerance; it does not cap the profile.

A site category with no template gets a constant annual-average power and
no thermodynamic characterization. In example 3, a missing library file is
reported explicitly for empirical site types; use `custom_site` for a
deliberately uncharacterized annual value.
For the 1,000 MWh/a paper example above, the documented library selects a
1,292 MWh/a template. The scaled streams are about 695 MWh/a of air at
60 °C and 305 MWh/a of flue/process gas at 115 °C. Their common
DWD heat-balance reference is 9.6 °C, not an allowable cooling temperature.

### Typical operating pattern (`typical_industry`)

We select the same reference site as above for the **stream energy shares,
carriers and temperatures**. Only the timing is replaced. Every stream of the
synthetic site follows the same branch-level timing pattern. It does not
preserve simultaneous or staggered operation reported for the reference site.

1. **Hours per day:** take the median of valid structured PfA daily hours.
   Each site contributes once, using the stream with its largest reported
   annual heat (ties: original PfA row order). Missing entries do not enter
   the median. Use 24 h/day only if the sample has no valid observation.
2. **Weekend:** use the majority of the explicit weekend responses for those
   streams. A tie means Monday–Friday; no observed response means seven days.
   Shift starts and fractional hours use the same model rules as above.
3. **Seasonal shape:** use sites whose positive-heat streams all have twelve
   valid monthly values with a positive total. Convert each stream's monthly
   means to energy shares by accounting for calendar month length. Weight
   those shares by the reported annual heat of each stream within its site.
   Then take a median for each month across sites, with one vote per site.
   If only one site contributes, use its reported monthly shape; it is not
   evidence of a representative pattern across the industry. If no site
   contributes or the median vector sums to zero, use constant monthly mean
   power (monthly energy proportional to calendar hours), with no seasonal signal.
4. **Scale:** distribute each stream's annual share over its modeled active
   hours so the total matches the requested annual heat. For 1,000 MWh/a both
   variants return 1,000 MWh/a; their hourly and monthly distributions can
   differ. A reported peak is not a benchmark for the synthetic timing.

Fill values from reference-site reconstruction never enter these medians.
The exported timing basis records the observed or fallback rule used. This
is not a median of measured hourly time series or a prediction of a specific
site's shifts. An unavailable site type raises an error in this mode instead
of silently substituting annual-average power.

## Technical reference sources

**Data centres.** Use the entered electrical IT power directly and keep it
constant over the model year. The input describes operation, not installed
electrical capacity; no load factor is applied. We set generated heat equal
to electrical IT power, following [Socci et al. (2024), section 2](https://doi.org/10.1016/j.energy.2024.134013).
The model assumes full collection in the selected air or liquid stream,
an idealized source potential rather than a measured recovery rate or
heat delivered to the network. The warm/cold source pairs are
38/26 °C for air ([UBA air-cooling example](https://www.umweltbundesamt.de/publikationen/umweltzeichen-blauer-engel-fuer-rechenzentren))
and 55/45 °C for water ([UBA warm-water cooling example](https://www.umweltbundesamt.de/themen/klima-energie/fluorierte-treibhausgase-fckw/natuerliche-kaeltemittel-in-stationaeren-anlagen/anwendungen/rechenzentrumsklimatisierung)).
At 500 kW electrical IT power this gives 500 kW / 4,380 MWh/a for both
variants. If annual source heat at the collection point is known, use it
directly and divide it by 8,760 h.
For older inputs, replace the former nameplate input with the actual
electrical IT power at the assumed operating point. A nameplate value is
not equivalent to the new input.

**Wastewater treatment.** Model heat on the treated effluent, not raw
sewage. The inlet range of 10 to 20 °C is informed by the reported seasonal
effluent temperatures of [Roeti WWTP](https://www.abfall-sh.ch/roeti/content/anlage/fernwaerme/).
The smooth annual cosine (mean 15 °C, coldest at 00:00 on 15 January) is
synthetic. The modelled cooling per hour is `max(0 K, T_in - 10 °C)`,
without a separate maximum temperature drop. If the inlet is at or below
10 °C, the source power is zero and the outlet equals the inlet.
The [Rheinbach heat plan (May 2026), section 4.3.6.3, p. 87](https://www.rheinbach.de/fileadmin/user_upload/Zukunft_gestalten/Klima-_und_Umweltschutz/Kommunale_W%C3%A4rmeplanung_Stadt_Rheinbach_final__Stand_Mai_2026_.pdf)
uses 10 °C as a minimum after cooling the treated effluent. The
[FiW et al. report (2000), section 4.1.2.11, p. 57](https://www.lanuv.nrw.de/fileadmin/forschung/wasser/klaeranlage_abwasser/FIW_Entwicklung_eines_Managementkonzeptes_fuer_eine_wirtschaftliche_Energiebereitstellung.pdf)
also gives about 10 °C as a lower reference for the effluent. Our combination
is a model case, not a general permit limit or a claim about operation at
Roeti. It describes source-side potential, not the heat guaranteed to be
usable by a heat exchanger or heat network.

Use constant measured mean flow if supplied, or approximate it with
150 L/(PE·day) ([AbwV Annex 1](https://www.gesetze-im-internet.de/abwv/anhang_1.html)
as sizing context, not a site measurement). Use water density 1,000 kg/m³
and specific heat 4.18 kJ/(kg·K) by default. With flow in m³/h, hourly power
in kW is `density * specific_heat * flow * cooling / 3600`. The annual heat
is the integral of the seasonal profile, not the result at a constant
15 °C. For 10,000 PE, the assumed flow is 62.5 m³/h and the seasonal
profile yields 3,178.5 MWh/a. If annual heat is given instead, normalize
the seasonal cooling shape to that heat without inventing a flow.

For these two technical models the second temperature is the **modelled
outlet of the source circuit**, labelled `SOURCE_OUTLET`. For empirical
industry streams it is labelled `PFA_HEAT_BALANCE_REFERENCE`. Neither is a
network temperature. The model does not calculate industrial mass flows,
material-specific heat capacities, condensing enthalpy or the heat that
remains available above a specified network temperature.

## Implementation map

| Module | Responsibility |
| --- | --- |
| `pfa_sites.py`, `pfa_industries.py` | Site identifiers and optional industry assignment workflow |
| `pfa_sources.py`, `pfa_climate.py` | Per-stream classification, temperature reference and DWD coordinate lookup |
| `pfa_profile_library.py` | Offline builder, group joins and reusable site templates |
| `waste_heat_families.py`, `waste_heat_paths.py` | Site-type catalog and repository-relative data locations |
| `waste_heat_sources.py`, `waste_heat_profiles.py` | Size conversion, thermal reference models and 8,760-hour generator |
| `examples/e3_generate_waste_heat_profile.py` | Single site, CSV batch or eight demo cases; CSV, JSON and plots |
