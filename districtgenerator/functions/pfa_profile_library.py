"""Prepare a source profile library from the BfEE Platform for Waste Heat.

Annual heat, monthly power, availability and temperatures are PfA reports
(https://www.bfee-online.de/pfa). The profile grouping workbook maps reference
site IDs to group codes and optional WZ hints via its _Datenbasis sheet.
"""

import argparse
import json
import math
import re
from pathlib import Path

import numpy as np
import pandas as pd

from . import pfa_sources as s
from .pfa_sites import PROFILE_REFERENCE_SITE_ID, SITE_ID
from .waste_heat_families import NON_PFA_SITE_TYPES, PROFILE_GROUP_SITE_TYPES
from .waste_heat_paths import (
    DEFAULT_DWD_GRID,
    DEFAULT_PFA_EXPORT,
    DEFAULT_PLZ_COORDINATES,
    DEFAULT_PROFILE_GROUPS,
    DEFAULT_PROFILE_LIBRARY,
)
from .waste_heat_profiles import MONTH_CALENDAR_HOURS, PROFILE_LIBRARY_VERSION


MONTHS = (
    "Januar", "Februar", "M\u00e4rz", "April", "Mai", "Juni", "Juli", "August",
    "September", "Oktober", "November", "Dezember",
)
MONTH_COLUMNS = [f"Leistungsprofil {name} (in kW)" for name in MONTHS]
DAILY = "Durchschnittliche t\u00e4gl. Verf\u00fcgbarkeit (in h)"
WEEKEND = "Verf\u00fcgbarkeit am Wochenende"
AVAILABILITY = "Verf\u00fcgbarkeit"
WEEKLY_PATTERN = re.compile(r"([57])\s+tage\s+(\d{1,2})(?:[.,](\d+))?\s+std\b")


def _finite(value):
    return float(value) if value is not None and pd.notna(value) and math.isfinite(value) else None


def _operating_hours(row):
    average = _finite(row[DAILY])
    weekend = s._normalize(row[WEEKEND]).strip()
    pattern = WEEKLY_PATTERN.search(s._normalize(row[AVAILABILITY]))
    weekly = {"ja": 7, "nein": 5}.get(weekend)
    timing = "PFA_AVAILABILITY"
    if weekly is None:
        weekly = int(pattern[1]) if pattern else 7
        if not pattern:
            timing = "MODEL_WEEKLY_FALLBACK"
    elif pattern and weekly != int(pattern[1]):
        timing = "PFA_AVAILABILITY_CONFLICT"
    if average is None or not 0 < average <= 24:
        average = float(pattern[2] + "." + (pattern[3] or "0")) if pattern else 24.0
        if not 0 < average <= 24:
            average = 24.0
        if not pattern:
            timing = "MODEL_DAILY_FALLBACK"
    return float(average), weekly, timing


def _month_means(row):
    means = np.asarray([row[column] for column in MONTH_COLUMNS], dtype=float)
    valid = np.isfinite(means) & (means >= 0)
    if not (valid & (means > 0)).any():
        return [1.0] * 12, "MODEL_NO_SEASONALITY"
    if not valid.all():
        means[~valid] = means[valid].mean()
        return means.tolist(), "MODEL_MISSING_MONTHS"
    return means.tolist(), "PFA_MONTHLY_MEANS"


def _site_type(group, codes, text):
    candidates = PROFILE_GROUP_SITE_TYPES[group]
    if len(candidates) == 1:
        return candidates[0] if candidates[0] not in NON_PFA_SITE_TYPES else None

    if group == "G03":
        return "mining_refining"
    if group == "G15":
        return "manufacturing" if codes and all(code.startswith("31") for code in codes) else "wood_processing"
    if group == "G26":
        matches = [
            family for family, pattern in (
                ("cement_clinker", r"\b(?:zementklinker|klinker(?:herstellung|produktion|ofen|kuehler)|drehofen)\w*"),
                ("lime", r"\b(?:kalkwerk|kalkofen|branntkalk|kalkbrennerei)\w*"),
                ("gypsum", r"\b(?:gipswerk|gipsproduktion|gipsherstellung|gipskarton|gipsfaserplat)\w*"),
            ) if re.search(pattern, text)
        ]
        return matches[0] if len(matches) == 1 else "mineral_products"
    if group == "G29":
        if codes and all(code.startswith("24.4") for code in codes):
            return "nonferrous_metals"
        if codes and all(code.startswith(("24.1", "24.3")) for code in codes):
            return "steel"
        return None
    if group in {"G31", "G39", "G40"}:
        if re.search(r"\b(?:oberflaechenveredl|haerterei|waermebehandlung)\w*", text):
            return "metal_treatment"
        return "manufacturing"
    if group == "G43":
        if re.search(r"\b(?:heizkraftwerk|heizwerk)\w*", text):
            return "heating_plant"
        if re.search(r"\b(?:dampf|kohlen?|gas|kern|thermische[nr]?\s+)\w*kraftwerk|\b(?:turbinen)?abdampf\b", text):
            return "thermal_power_plant"
        return None
    if group in {"G45", "G46"}:
        if re.search(r"\b(?:muellverbrenn|abfallverbrenn|ersatzbrennstoffkraftwerk|muellheizkraftwerk)\w*", text):
            return "waste_thermal_treatment"
        return None
    if group in {"G47", "G50", "G51"}:
        if re.search(r"\b(?:kuehlhaus|tiefkuehllager|kuehllager|kuehllogistik|tiefkuehlhaus)\w*", text):
            return "cold_storage"
        return "service_site" if group == "G47" else None
    if group == "G48":
        if (codes and all(code.startswith("47.2") for code in codes)
                or re.search(r"\b(?:supermarkt|lebensmittelmarkt|kuehltheke)\w*", text)):
            return "food_retail"
        return "service_site"
    return None


def _link_groups(potentials, profile_groups):
    ref = profile_groups[["Standort_ID", "Experiment_Gruppe", "Profil_WZ_Code"]].drop_duplicates()
    ref = ref.loc[ref["Experiment_Gruppe"].isin(PROFILE_GROUP_SITE_TYPES)]
    ref = ref.loc[~ref["Standort_ID"].duplicated(keep=False)]
    links = potentials[[SITE_ID, PROFILE_REFERENCE_SITE_ID]].drop_duplicates()
    links = links.loc[~links[PROFILE_REFERENCE_SITE_ID].duplicated(keep=False)]
    return links.merge(ref, left_on=PROFILE_REFERENCE_SITE_ID, right_on="Standort_ID", validate="many_to_one")


def _stream_template(row):
    daily, weekly, availability_basis = _operating_hours(row)
    means, month_basis = _month_means(row)
    carrier = row[s.MODEL_MEDIUM]
    peak = _finite(row[s.PFA_POWER])
    return {
        "id": f"PFA_{row['Originaldatensatz_ID']}",
        "annual_heat_kwh": float(row[s.HEAT]),
        "carrier": carrier if carrier in (*s.MODELED_MEDIA, s.DIFFUSE) else None,
        "inlet_c": _finite(row[s.MODEL_INLET]),
        "reference_c": _finite(row[s.MODEL_REFERENCE]),
        "reference_basis": row[s.MODEL_REFERENCE_STATUS],
        "carrier_basis": row[s.MODEL_MEDIUM_STATUS],
        "reported_peak_kw": peak if peak and peak > 0 else None,
        "daily_hours": daily,
        "weekly_days": weekly,
        "month_mean_kw": means,
        "timing_basis": f"{availability_basis}/{month_basis}",
    }


def _reported_site_timing(positive):
    """Keep genuine timing observations separate from reconstructed templates."""
    dominant = positive.sort_values([s.HEAT, "Originaldatensatz_ID"], ascending=[False, True]).iloc[0]
    daily = _finite(dominant[DAILY])
    days = {"ja": 7, "nein": 5}.get(s._normalize(dominant[WEEKEND]).strip())
    monthly = positive[MONTH_COLUMNS].to_numpy(dtype=float) * MONTH_CALENDAR_HOURS
    totals = monthly.sum(axis=1)
    shares = None
    if np.all(np.isfinite(monthly) & (monthly >= 0)) and np.all(np.isfinite(totals) & (totals > 0)):
        shares = np.average(monthly / totals[:, None], axis=0, weights=positive[s.HEAT]).tolist()
    return {
        "daily_hours": daily if daily is not None and 0 < daily <= 24 else None,
        "weekly_days": days,
        "monthly_energy_shares": shares,
    }


def build_profile_library(potentials, profile_groups):
    """Build candidates without discarding positive heat from unresolved streams."""
    columns = [s.HEAT, s.PFA_POWER, DAILY, *MONTH_COLUMNS]
    data = potentials.copy()
    data[columns] = data[columns].apply(s._numeric_temperature)
    links = _link_groups(data, profile_groups)
    group_refs = {site: ref for site, ref in links.groupby(SITE_ID)}
    templates = {}
    for site_id, rows in data.groupby(SITE_ID):
        ref = group_refs.get(site_id)
        if ref is None or ref["Experiment_Gruppe"].nunique() != 1:
            continue
        heat = rows[s.HEAT]
        positive = rows.loc[np.isfinite(heat) & heat.gt(0)]
        if positive.empty:
            continue
        text = " ".join(s._normalize(value) for col in ("Firmenname", "Standortname", s.NAME)
                        for value in rows[col].unique())
        group = ref["Experiment_Gruppe"].iloc[0]
        codes = {code.strip() for code in ref["Profil_WZ_Code"] if code.strip()}
        if not (family := _site_type(group, codes, text)):
            continue
        streams = [_stream_template(row) for row in positive.to_dict("records")]
        total = sum(stream["annual_heat_kwh"] for stream in streams)
        characterized = sum(
            t["annual_heat_kwh"] for t in streams
            if t["carrier"] in s.MODELED_MEDIA and t["inlet_c"] is not None and t["reference_c"] is not None
            and t["reference_c"] < t["inlet_c"]
        )
        templates.setdefault(family, []).append({
            "site_id": site_id, "annual_heat_kwh": total, "evidence_share": characterized / total,
            "profile_group": group, "streams": streams, "reported_timing": _reported_site_timing(positive),
        })
    return {"version": PROFILE_LIBRARY_VERSION, "templates": templates}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path, nargs="?", default=DEFAULT_PFA_EXPORT,
                        help="PfA export (default: waste_heat/inputs/pfa_2025-10-06.xlsx)")
    parser.add_argument("profile_groups", type=Path, nargs="?", default=DEFAULT_PROFILE_GROUPS,
                        help="Profile grouping workbook (default: waste_heat/inputs/pfa_profile_groups.xlsx)")
    parser.add_argument("--dwd-grid", type=Path, default=DEFAULT_DWD_GRID,
                        help="DWD annual mean ASCII grid (default: waste_heat/inputs/dwd_airtemp_mean_1991_2020.asc.gz)")
    parser.add_argument("--output", type=Path, default=DEFAULT_PROFILE_LIBRARY,
                        help="New library JSON (default: waste_heat/pfa_profile_library.json)")
    args = parser.parse_args()
    missing = [str(path) for path in (args.export, args.profile_groups, args.dwd_grid, DEFAULT_PLZ_COORDINATES)
               if not path.is_file()]
    if missing:
        parser.error("Required local input files not found: " + ", ".join(missing)
                     + ". See docs/waste_heat_profiles.md.")
    if args.output.exists():
        parser.error(f"Output already exists: {args.output}. Choose a new file with --output.")
    pfa = s.load_pfa_export(args.export, dwd_grid=args.dwd_grid)
    profile_groups = pd.read_excel(args.profile_groups, sheet_name="_Datenbasis", dtype=str, keep_default_na=False)
    library = build_profile_library(pfa, profile_groups)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as target:
        json.dump(library, target, allow_nan=False, separators=(",", ":"))
    for family, candidates in sorted(library["templates"].items()):
        print(f"{family}: {len(candidates)} candidates")
    print(f"Library: {args.output}")


if __name__ == "__main__":
    main()
