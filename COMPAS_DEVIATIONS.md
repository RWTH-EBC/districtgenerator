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

compas sets in its config: `PROFILE_NAMES=short`, `COMPRESS_PROFILES=True`, `SAVE_MINUTELY_PROFILES=False`,
`DHW_DESIGN=envelope`.

## Still in `aix-heat-dev-compas` (old structure), not yet ported

To be checked one by one: is it still needed by compas, and does it belong into `develop` or only into this branch?

| Topic | Old commits (examples) | First assessment |
|---|---|---|
| Additional scenario columns (`gmlId`, `f_PV`, U-values, roof geometry) and `check_values` for missing values | `03b14cd`, `9141d4a`, `e0040dc` | partly develop candidate |
| Reuse of user profiles of a base run, recalculation of missing buildings only | `7cc78cd`, `8a009ad`, `a89b6dc` | develop candidate |
| PV potential from roof geometry (several roof surfaces), `pv_standard` | `fa405ca`, `3f94d2f`, `ec5d07d`, `ea8b0a0`, `da8e6c3` | develop candidate (optional mode) |
| Measured U-values per building, insulation thickness (`calcThick`) | `842949a`, `fe4e195`, `1e9c8b7` | port as legacy (off by default), currently not used |
| Larger pipes in the simple heating network | `7095647` | to check |
| Duplicate `create_el_wrapper` call in `Users` | `fccdd65` | bug, still in develop (Dec 2026), fix belongs into develop |
| `districtgenerator.egg-info` is tracked in git although it is in `.gitignore` | - | develop: `git rm -r --cached districtgenerator.egg-info` |
