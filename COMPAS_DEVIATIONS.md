# Deviations of `aix-heat-dev` from `develop`

`aix-heat-dev` is the districtgenerator branch used by compas. It follows `develop` and only adds what compas
needs. Every difference to `develop` is listed here, so that it can be moved to `develop` later or dropped.

Rules:

- Every change in `aix-heat-dev` that is not in `develop` gets a row in "Changes in this branch".
- Changes that are useful for everyone are marked as develop candidates and get an issue.
- When a change is in `develop`, remove its row after merging `develop` into `aix-heat-dev`.
- Keep the default behaviour of `develop` unchanged, add new behaviour behind parameters or config flags.

## Changes in this branch

| Change | Files | Develop candidate | Issue |
|---|---|---|---|
| `Datahandler(demands_path=..., generation_path=...)`: own folders for demand and generation profiles | `datahandler.py`, `utilities/paths.py`, `buildings/profiles/demand_generation.py`, `buildings/typology/mixed_use.py`, `energy_systems/building_energy_system.py`, `energy_systems/central_energy_system.py` | yes | (to be created) |
| `Datahandler(global_config=...)`: pass an already loaded configuration | `datahandler.py` | yes | same issue |
| Profile file options `PROFILE_NAMES`, `COMPRESS_PROFILES`, `SAVE_MINUTELY_PROFILES`, `DHW_DESIGN`; rounding of all time series to 3 decimals; loading of `.csv` and `.csv.gz`; `gmlId` in the static file. Prepared for develop on branch `profile-file-options` | `file_io/profile_store.py`, `settings/defaults.py`, `datahandler.py`, `buildings/district.py`, `buildings/typology/mixed_use.py`, `buildings/profiles/demand_generation.py`, `buildings/scenario_validation.py`, `energy_systems/building_energy_system.py` | yes | (to be created) |
| Optional scenario columns `number_of_floors`, `height`, `nb_flats`, `nb_occ` (used for the residential geometry and the users; invalid values are logged and replaced). Prepared for develop on branch `scenario-building-data` | `buildings/building_data.py`, `buildings/typology/residential.py`, `buildings/profiles/users.py`, `buildings/district.py`, `buildings/scenario_validation.py` | yes | (to be created, text in `issue_scenario_building_data.md`) |
| Scenario columns of compas accepted: `f_PV` instead of `f_PV1`/`f_PV2` (`f_PV + f_STC > 1` only warns), roof segments `roofShape`, `cardinalDirection`, `roofInclination`, `surfaceAreaSuitableForSolarPV` (unusable segments warn, standard PV applies), legacy U-values `thermalTransmittance{Facade,Window,Roof,Floor}` (not used). `load_scenario` sets `f_PV1 = f_PV`, `f_PV2 = 0` (PV on side `gamma_PV` of the TABULA roof, as in the old compas branch) | `buildings/scenario_validation.py`, `buildings/roof_segments.py`, `buildings/district.py` | no | - |
| `PV_ROOF_SEGMENTS` (replaces the old parameter `pv_standard`, default off): PV on the roof segments of the scenario, net areas covered with whole modules per segment, own tilt and azimuth, flat roofs 35°; battery sized on this PV area; STC as in develop; buildings without usable segments use the standard PV | `energy_systems/roof_pv.py`, `energy_systems/building_energy_system.py`, `time_series/clustering.py`, `settings/defaults.py`, `datahandler.py` | no | - |
| `GEOMETRY_SEED_FROM_GML_ID`: geometry of residential buildings drawn from the `gmlId` (same derivation as the old compas branch), independent of `RANDOM_SEED`; default off | `settings/defaults.py`, `utilities/randomness.py`, `datahandler.py`, `buildings/district.py`, `buildings/typology/mixed_use.py` | no | - |
| `generateDistrictComplete(allow_hybrid=..., user_profiles_path=...)`: load buildings whose files exist (same `gmlId`), take user profiles of residential buildings from a base run (matched by `gmlId`, mixed parts separately), pure load mode refuses files of another building. The old `SAVE_OCC_PROF` (`occ_prof.csv`) is not ported, it is replaced by `user_profiles_path` | `file_io/profile_reuse.py`, `buildings/profiles/demand_generation.py`, `datahandler.py` | no | - |
| `PARALLELIZATION=none`: serial demand generation without pool (needed by compas with `NUM_PROCESSES_BES > 1`). Prepared for develop on branch `serial-demand-generation` | `buildings/profiles/demand_generation.py`, `settings/defaults.py` | yes | (to be created, text in `C:\Local-AI\issue_texte_districtgenerator.md`, no. 6) |
| Revert of develop PR #172 (`4d2ec5a`, central heat pump COP selection): changes the operating costs of e7/e8, but the reference results were not updated, so `tests/test_results.py` fails. **Before the next merge of `develop`, revert this revert** (`git revert 938b1a2`), otherwise #172 stays removed | `settings/defaults.py`, `optimization/energy_hub_parameters.py`, `.env.CONFIG.EXAMPLE` | - | fix in develop (reference results) |
| Legacy `USE_SCENARIO_U_VALUES` (measured U-values of the scenario replace the TABULA values of residential buildings) and `CALC_INSULATION_THICKNESS` (`envelope.thick_req`, 5R1C only), both off by default and currently not used by compas. Not ported: the U-value comparison log and `thick_req` in the static file | `buildings/thermal/legacy_u_values.py`, `buildings/thermal/model_5r1c/envelope.py`, `buildings/thermal/model_7r2c/envelope.py`, `settings/defaults.py` | no | - |
| `PIPE_SIZE_FALLBACK`: simple thermal network uses the largest pipe with a warning instead of an error if the required DN exceeds the catalogue; default off | `energy_systems/heating_network.py`, `settings/defaults.py` | yes | (to be created, text in `C:\Local-AI\issue_texte_districtgenerator.md`, no. 8) |

compas sets in its config: `PROFILE_NAMES=short`, `COMPRESS_PROFILES=True`, `SAVE_MINUTELY_PROFILES=False`,
`DHW_DESIGN=envelope`, `GEOMETRY_SEED_FROM_GML_ID=True`, `PIPE_SIZE_FALLBACK=True`, `PV_ROOF_SEGMENTS=True`
(former `pv_standard=False`); with zone-parallel runs `PARALLELIZATION=none`.

## Still in `aix-heat-dev-compas` (old structure), not yet ported

To be checked one by one: is it still needed by compas, and does it belong into `develop` or only into this branch?

| Topic | Old commits (examples) | First assessment |
|---|---|---|
| Duplicate `create_el_wrapper` call in `Users` | `fccdd65` | bug, still in develop (Dec 2026), fix belongs into develop |
| `districtgenerator.egg-info` is tracked in git although it is in `.gitignore` | - | develop: `git rm -r --cached districtgenerator.egg-info` |
