"""Generate source-side waste heat profiles for one site, a CSV batch or the demo."""

from __future__ import annotations

import argparse
import calendar
import csv
import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path

import numpy as np

from districtgenerator.data_handling.config import PhysicsConfig, WasteHeatConfig
from districtgenerator.functions.waste_heat_families import ANNUAL_HEAT, NON_PFA_SITE_TYPES, SITE_TYPES
from districtgenerator.functions.waste_heat_paths import DEFAULT_PROFILE_LIBRARY
from districtgenerator.functions.waste_heat_profiles import (
    generate_hourly_waste_heat,
    load_pfa_profile_library,
)
from districtgenerator.functions.waste_heat_sources import (
    REFERENCE_YEAR_HOURS,
    estimate_reference_source_heat,
)


YEAR = 2045  # Non-leap TRY calendar, with 1 January on a Sunday.
DEMO_CASES = (
    ("paper", "Papierherstellung", "pulp_paper", "annual_heat_kwh", 2_000_000),
    ("dairy", "Molkerei", "dairy", "annual_heat_kwh", 2_000_000),
    ("bakery", "Backwaren", "bakery", "annual_heat_kwh", 2_000_000),
    ("glass", "Glasherstellung", "glass", "annual_heat_kwh", 2_000_000),
    ("air", "Rechenzentrum (Luft)", "data_center_air", "it_power_kw", 500),
    ("liquid", "Rechenzentrum (Wasser)", "data_center_liquid", "it_power_kw", 500),
    ("plant", "Klaeranlage (10.000 EW)", "wastewater_treatment_effluent", "population_equivalent", 10000),
    ("plant_annual", "Klaeranlage (2 GWh/a)", "wastewater_treatment_effluent", "annual_heat_kwh", 2_000_000),
)
SIZE_INPUTS = sorted({size.key for site in SITE_TYPES.values() for size in site.size_inputs})
_CASE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


@dataclass(frozen=True)
class Case:
    key: str
    label: str
    config: WasteHeatConfig


def make_case(key, label, site_type, size_input, size, distance_m, profile_mode=None):
    if not _CASE_ID.fullmatch(key):
        raise ValueError(f"Invalid case ID {key!r}: use up to 64 letters, digits, dashes or underscores.")
    config = WasteHeatConfig(site_type=site_type, size_input=size_input or ANNUAL_HEAT.key,
                             size=size, distance_m=distance_m, profile_mode=profile_mode or "reference_site")
    return Case(key, label or SITE_TYPES[config.site_type].label, config)


def read_batch(path):
    required = {"case", "site_type", "size", "distance_m"}
    allowed = required | {"label", "size_input", "profile_mode"}
    cases = []
    seen = set()
    with path.open(encoding="utf-8-sig", newline="") as file:
        header = file.readline()
        if not header.strip():
            raise ValueError("The batch CSV is empty.")
        dialect = csv.Sniffer().sniff(header, delimiters=",;")
        file.seek(0)
        reader = csv.DictReader(file, dialect=dialect, skipinitialspace=True)
        names = reader.fieldnames or []
        if len(set(names)) != len(names) or not required.issubset(names) or set(names) - allowed:
            raise ValueError("Batch header: case,site_type,size,distance_m[,size_input,label,profile_mode].")
        for row in reader:
            try:
                if None in row or any(v is None for v in row.values()):
                    raise ValueError("The number of values must match the header.")
                fields = {k: v.strip() for k, v in row.items()}
                case = make_case(fields["case"], fields.get("label"), fields["site_type"],
                                 fields.get("size_input"), fields["size"], fields["distance_m"],
                                 fields.get("profile_mode"))
                if case.key.casefold() in seen:
                    raise ValueError(f"Duplicate case ID {case.key!r}.")
                seen.add(case.key.casefold())
                cases.append(case)
            except ValueError as err:
                raise ValueError(f"CSV row {reader.line_num}: {err}") from err
    if not cases:
        raise ValueError("The batch CSV contains no scenarios.")
    return cases


def export(cases, output, library_path, *, year=YEAR, plots=True):
    needs_library = any(case.config.site_type not in NON_PFA_SITE_TYPES for case in cases)
    if needs_library and not library_path.is_file():
        raise FileNotFoundError(f"PfA profile library not found: {library_path}. Build it as described in "
                                "docs/waste_heat_profiles.md.")
    library = load_pfa_profile_library(library_path) if needs_library else {}
    start = datetime(year, 1, 1)
    ticks = [start + timedelta(hours=i) for i in range(REFERENCE_YEAR_HOURS)]
    months = np.array([stamp.month for stamp in ticks])
    monday = (7 - start.weekday()) % 7
    week = slice(24 * monday, 24 * (monday + 7))
    entries = {}
    physics = PhysicsConfig()
    hourly_path = output / "Abwaermeprofile_Stundenwerte.csv"
    summary_path = output / "profile_examples.json"
    plot_paths = {case.key: output / f"profile_{case.key}.png" for case in cases} if plots else {}
    for path in (hourly_path, summary_path, *plot_paths.values()):
        if path.exists():
            raise FileExistsError(f"Output already exists: {path}. Use a new --output directory.")
    output.mkdir(parents=True, exist_ok=True)
    with hourly_path.open("x", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file, delimiter=";")
        writer.writerow(("case", "hour_of_year", "model_timestamp", "stream_id", "carrier", "power_kw",
                         "tin_c", "lower_c", "lower_kind"))
        for case in cases:
            key, label, config = case.key, case.label, case.config
            reference = estimate_reference_source_heat(config, physics)
            profile = generate_hourly_waste_heat(reference, first_weekday=start.weekday(), pfa_library=library,
                                                profile_mode=config.profile_mode)
            power = profile.power_kw
            if profile.streams[0].timing_basis == "UNCHARACTERIZED_NO_PFA_TEMPLATE":
                print(f"Warning: {key}: no PfA template; annual-average power only, no temperature data.",
                      file=sys.stderr)
            streams = []
            for stream in profile.streams:
                arrays = stream.power_kw, stream.inlet_temperature_c, stream.lower_temperature_c
                for i, (p, t_in, t_low) in enumerate(zip(*arrays)):
                    writer.writerow((key, i + 1, ticks[i].isoformat(timespec="minutes"), stream.stream_id,
                                     stream.carrier, f"{p:.8f}", finite(t_in), finite(t_low),
                                     stream.lower_temperature_kind))
                streams.append({
                    "id": stream.stream_id,
                    "carrier": stream.carrier,
                    "energy_mwh": stream.annual_heat_kwh / 1000,
                    "monthly_mwh": monthly(stream.power_kw, months),
                    "week_kw": stream.power_kw[week].tolist(),
                    "daily_kw": daily(stream.power_kw),
                    "daily_tin": [finite(v) for v in stream.inlet_temperature_c[::24]],
                    "daily_lower": [finite(v) for v in stream.lower_temperature_c[::24]],
                    "active_hours": int(np.count_nonzero(stream.power_kw)),
                    "peak_kw": float(stream.power_kw.max()),
                    "characterized": bool(stream.is_characterized),
                    "thermal_basis": stream.thermal_basis,
                    "carrier_basis": stream.carrier_basis,
                    "timing_basis": stream.timing_basis,
                    "lower_kind": stream.lower_temperature_kind,
                    "peak_flag": bool(stream.exceeds_scaled_reported_peak),
                })
            entries[key] = {
                "label": label, "site_type": config.site_type, "size_input": config.size_input,
                "profile_mode": config.profile_mode if config.site_type not in NON_PFA_SITE_TYPES else None,
                "size": config.size, "size_unit": config.size_definition.unit, "distance_m": config.distance_m,
                "template": profile.template_site_id,
                "annual_mwh": profile.annual_heat_kwh / 1000,
                "uncharacterized_mwh": profile.uncharacterized_heat_kwh / 1000,
                "peak_kw": float(power.max()), "mean_kw": float(power.mean()),
                "flow_m3_h": reference.mean_flow_m3_h,
                "monthly_mwh": monthly(power, months),
                "daily_kw": daily(power), "week_kw": power[week].tolist(), "streams": streams,
            }
            if plots:
                plot_profile(entries[key], plot_paths[key], ticks[week.start])
    with summary_path.open("x", encoding="utf-8") as file:
        json.dump({
            "year": year, "week_start": ticks[week.start].isoformat(timespec="minutes"),
            "library_sha256": sha256(library_path.read_bytes()).hexdigest() if needs_library else None,
            "library_sites": sum(map(len, library.values())),
            "library_streams": sum(len(site["streams"]) for sites in library.values() for site in sites),
            "library_families": len(library), "cases": entries,
        }, file, ensure_ascii=False, allow_nan=False)
    print(f"Generated {len(entries)} case(s) in {output}")


def monthly(power, months):
    return (np.bincount(months, weights=power, minlength=13)[1:] / 1000).tolist()


def daily(power):
    return power.reshape(-1, 24).mean(axis=1).tolist()


def finite(value):
    return float(value) if np.isfinite(value) else None


def plot_profile(entry, path, week_start):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from matplotlib.lines import Line2D

    figure = Figure(figsize=(11, 8.4), layout="constrained")
    FigureCanvasAgg(figure)
    monthly_ax, week_ax, temp_ax = figure.subplots(3, 1)
    figure.suptitle(entry["label"], x=0.02, ha="left", color="#00549F", fontsize=18, fontweight="bold")
    colors = ("#00549F", "#007983", "#C86722", "#844880", "#556B34")
    carrier_names = {"WASSER": "Wasser", "LUFT": "Luft", "RAUCH_PROZESSGAS": "Rauch-/Prozessgas",
                     "WASSERDAMPF": "Dampf", "THERMOOEL": "Thermo\u00f6l", "GLYKOL": "Glykol",
                     "KAELTEMITTEL": "K\u00e4ltemittel", "DIFFUS": "Diffuse W\u00e4rme"}
    streams = sorted(enumerate(entry["streams"], 1), key=lambda pair: -pair[1]["energy_mwh"])
    months = range(12)
    labels = ("Jan", "Feb", "M\u00e4r", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez")
    month_days = np.cumsum([0, 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30])
    bottom = np.zeros(12)
    has_temp = False
    for (i, stream), color in zip(streams, colors):
        carrier = carrier_names.get(stream["carrier"], stream["carrier"] or "Ungekl\u00e4rt")
        label = f"{i}: {carrier}"
        monthly_ax.bar(months, stream["monthly_mwh"], bottom=bottom, width=0.72, color=color, label=label)
        bottom += stream["monthly_mwh"]
        if any(t is not None for t in stream["daily_tin"]):
            temp_ax.plot(stream["daily_tin"], color=color, lw=1.7)
            temp_ax.plot(stream["daily_lower"], color=color, lw=1.7, linestyle="--")
            has_temp = True
    if len(streams) > len(colors):
        monthly_ax.bar(months, np.asarray(entry["monthly_mwh"]) - bottom,
                       bottom=bottom, width=0.72, color="#8D979E", label="Weitere W\u00e4rmestr\u00f6me")
    monthly_ax.set_xticks(months, labels)
    annual_label = f"{entry['annual_mwh']:,.1f}".translate(str.maketrans(",.", ".,"))
    monthly_ax.set_ylabel("W\u00e4rme (MWh)")
    monthly_ax.set_title(f"Monatsw\u00e4rme | {annual_label} MWh/a", loc="left")
    monthly_ax.legend(loc="upper right", ncols=3, frameon=False, fontsize=8)
    monthly_ax.margins(y=0.30)

    week_ax.stairs(entry["week_kw"], color=colors[0], linewidth=1.45, baseline=None)
    week_ax.set_xlim(0, 168)
    week_ax.set_xticks(range(12, 168, 24), ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"))
    week_ax.set_ylabel("Leistung (kW)")
    week_ax.set_title(f"Stundenprofil | Beispielwoche ab {week_start:%d.%m.%Y}", loc="left")
    week_ax.set_ylim(bottom=0)

    temp_ax.set_xticks(month_days, labels)
    temp_ax.set_xlim(0, 365)
    temp_ax.set_ylabel("Temperatur (\u00b0C)")
    temp_ax.set_title("Temperaturen am Quellstandort", loc="left")
    if has_temp:
        kind = "Austritt" if any(s["lower_kind"] == "SOURCE_OUTLET" for _, s in streams) else "PfA-Rechenbezug"
        temp_ax.legend(handles=[Line2D([0], [0], color="#233546", label="Eintritt"),
                               Line2D([0], [0], color="#233546", linestyle="--", label=kind)],
                       loc="upper right", ncols=2, frameon=False, fontsize=8)
    else:
        temp_ax.text(0.5, 0.5, "Keine Temperaturangaben f\u00fcr diese Quelle", ha="center",
                     va="center", transform=temp_ax.transAxes)
        temp_ax.set_yticks([])
    for axis in (monthly_ax, week_ax, temp_ax):
        axis.spines[["top", "right"]].set_visible(False)
        axis.spines[["left", "bottom"]].set_color("#A9B7C1")
        axis.set_axisbelow(True)
        axis.grid(axis="y", color="#DCE5EB", linewidth=0.8)
    figure.savefig(path, dpi=155)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--site-type", help="One site type; see --list-types")
    mode.add_argument("--batch", type=Path, help="CSV with one row per scenario")
    mode.add_argument("--demo", action="store_true", help="The eight documented example scenarios")
    mode.add_argument("--list-types", action="store_true", help="Print site types and allowed size inputs")
    size = parser.add_mutually_exclusive_group()
    size.add_argument("--size", type=float, help="Size in the unit indicated by --size-input (default: kWh/a)")
    size.add_argument("--annual-heat-mwh", type=float, help="Shortcut for annual heat specified in MWh/a")
    parser.add_argument("--size-input", choices=SIZE_INPUTS)
    parser.add_argument("--profile-mode", choices=("reference_site", "typical_industry"),
                        help="PfA timing mode (default: reference_site)")
    parser.add_argument("--distance-m", type=float)
    parser.add_argument("--year", type=int, default=YEAR, help="Non-leap model calendar year (default: 2045)")
    parser.add_argument("--output", type=Path, help="Directory for CSV, JSON and one PNG per case")
    parser.add_argument("--library", type=Path, default=DEFAULT_PROFILE_LIBRARY,
                        help="Prepared PfA JSON for industry (default: data/waste_heat/pfa_profile_library.json)")
    parser.add_argument("--no-plots", action="store_true", help="Export data only")
    args = parser.parse_args()
    if args.list_types:
        for key, site in SITE_TYPES.items():
            sizes = ", ".join(f"{option.key} ({option.unit})" for option in site.size_inputs)
            print(f"{key}: {site.label} | {sizes}")
        return
    if args.output is None:
        parser.error("--output is required to generate profiles.")
    if not 1 <= args.year <= 9999 or calendar.isleap(args.year):
        parser.error("--year must be a non-leap year from 1 to 9999.")
    if args.site_type is None and any(v is not None for v in (args.size, args.annual_heat_mwh, args.size_input,
                                                             args.distance_m, args.profile_mode)):
        parser.error("Single-site inputs require --site-type; batch inputs belong in the CSV.")
    try:
        if args.batch:
            cases = read_batch(args.batch)
        elif args.demo:
            cases = [make_case(*case, distance_m=0) for case in DEMO_CASES]
        else:
            if args.distance_m is None or (args.size is None and args.annual_heat_mwh is None):
                parser.error("--site-type requires --distance-m and --size or --annual-heat-mwh.")
            if args.annual_heat_mwh is not None and args.size_input is not None:
                parser.error("--annual-heat-mwh does not take --size-input.")
            value = args.size if args.annual_heat_mwh is None else args.annual_heat_mwh * 1000
            cases = [make_case(args.site_type, None, args.site_type, args.size_input, value, args.distance_m,
                               args.profile_mode)]
        export(cases, args.output, args.library, year=args.year, plots=not args.no_plots)
    except (ValueError, OSError, csv.Error) as err:
        parser.error(str(err))


if __name__ == "__main__":
    main()
