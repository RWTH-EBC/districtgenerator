"""Assign WZ 2025 codes to BfEE Platform for Waste Heat (PfA) sites.

PfA site and operator data: https://www.bfee-online.de/pfa
Official WZ 2025 catalogue:
https://www.destatis.de/DE/Methoden/Klassifikationen/Gueter-Wirtschaftsklassifikationen/klassifikation-wz-2025.html
"""

import argparse
import csv
import io
import re
from pathlib import Path
from zipfile import ZipFile

import pandas as pd

from .pfa_sites import PROFILE_REFERENCE_SITE_ID, REASON, SITE_ID, STREET, _key_value, _parse_street
from .waste_heat_paths import DEFAULT_IAT_WORKBOOK, DEFAULT_PROFILE_GROUPS, DEFAULT_WZ_CATALOG


HEAT = "W\xe4rmemenge pro Jahr (in kWh/a)"
CODE = "WZ_Code"
STATUS = "WZ_Status"
EVIDENCE = "WZ_Beleg"
LEVEL = "WZ_Ebene"
TITLE = "WZ_Bezeichnung"
CONFIRMED, BROAD, OPEN = "BESTAETIGT", "GROB", "OFFEN"
ASSIGNMENT_SHEET = "WZ_Pruefung"
WZ_UNIT_ID = "WZ_Einheit_ID"
OPERATOR_HINT = "WZ_Branchenhinweis_Betreiber"
OPERATOR_SOURCE = "WZ_Branchenhinweis_Quelle"
OPERATOR_FIELDS = [OPERATOR_HINT, OPERATOR_SOURCE]
HINT, HINT_STATUS = "Profilreferenz_WZ_Hinweis", "Profilreferenz_Abgleich"
IAT_SHEET = "Final_Dataset_070825"
IAT_ID = "IAT_Referenz_ID"
IAT_SECTOR, IAT_GOODS = "IAT_Branche", "IAT_Produktgruppe"
IAT_STATUS = "IAT_Abgleich"
IAT_MATCH, IAT_AMBIGUOUS, IAT_MISSING = "EINDEUTIG", "MEHRDEUTIG", "KEIN_TREFFER"
IAT_FIELDS = [IAT_ID, IAT_SECTOR, IAT_GOODS, IAT_STATUS]
WZ_PRIORITY = "WZ_Pruefprioritaet"
IAT_PRIORITY = "PRODUKTGRUPPE_OHNE_WZ_HINWEIS"
ASSIGNMENT_HEAT = "Jahreswaerme_kWh_a"
PROFILE_REFERENCE_MATCH, PROFILE_REFERENCE_MISSING = "EINDEUTIGER_HINWEIS", "KEIN_CODE_ZUORDENBAR"
ASSIGNMENT_FIELDS = [CODE, STATUS, EVIDENCE]
SITE_CONTEXT = {
    "Unternehmens_ID": "Unternehmens_ID",
    "Firmenname": "Firmenname",
    "Standortname": "Standortnamen",
    "Adresse": "Adresse",
    REASON: REASON,
    "Name des Abw\xe4rmepotentials": "Abwaermepotenziale",
    "Erg\xe4nzende Informationen zum Abw\xe4rmepotential": "Beschreibungen",
    "Weitere Hinweise": "Weitere Hinweise",
}

# The PfA groups the paper mills and Palm Power under the same company ID.
# Their certified activities are distinct at these three physical addresses.
_PALM_SITES = (
    ("Palm Allee 1", "73432", "Aalen"),
    ("Industriestrasse 23", "97483", "Eltmann"),
    ("Am Oberwald 2", "76744", "W\xf6rth am Rhein"),
)
_PALM_OPERATORS = (
    ("Papierfabrik Palm GmbH & Co. KG", "PALM_PAPIER", "Papierherstellung"),
    ("Palm Power GmbH & Co. KG", "PALM_POWER", "Strom- und W\xe4rmeerzeugung"),
)
_PALM_SOURCE = "https://www.palm.de/fileadmin/Papier/Zertifikate/AA_EL_WOE_ISO50001_DE.pdf"


def _require_columns(frame, columns, label):
    if missing := set(columns).difference(frame.columns):
        raise ValueError(f"{label}: missing columns {', '.join(sorted(missing))}.")


def _clean(series):
    return series.fillna("").astype(str).str.strip()


def _distinct_text(series):
    values = dict.fromkeys(value for value in _clean(series) if value)
    text = "\n".join(values)
    return text if len(text) <= 32767 else text[:32763] + " ..."


def _read_csv(path):
    return pd.read_csv(path, sep=";", dtype=str, keep_default_na=False, encoding="utf-8-sig")


def _positive_heat(values):
    heat = pd.to_numeric(_clean(values).str.replace(",", ".", regex=False), errors="coerce")
    return heat.where(heat.gt(0))


def load_wz_catalog(path):
    """Read the official WZ 2025 'Gliederung' CSV, directly or from its ZIP."""
    path = Path(path)
    if path.suffix.lower() == ".zip":
        with ZipFile(path) as archive:
            files = [name for name in archive.namelist() if name.lower().endswith(".csv")]
            if len(files) != 1:
                raise ValueError("The WZ 2025 ZIP must contain one Gliederung CSV.")
            text = archive.read(files[0]).decode("utf-8-sig")
    else:
        text = path.read_text(encoding="utf-8-sig")

    reader = csv.reader(io.StringIO(text), delimiter=";")
    for header in reader:
        if header[:3] == ["Schl\xfcssel WZ 2025", "Ebene", "Titel"]:
            break
    else:
        raise ValueError("Expected the official WZ 2025 Gliederung CSV (key, level, title).")

    codes = {}
    for row in reader:
        if not any(row):
            continue
        code, level, title = (field.strip() for field in row[:3])
        if not code or code in codes or level not in {"1", "2", "3", "4", "5"} or not title:
            raise ValueError(f"Invalid or duplicate WZ 2025 catalogue entry: {row!r}.")
        codes[code] = (int(level), title)
    if not codes:
        raise ValueError("The WZ 2025 catalogue is empty.")
    return codes


def _profile_reference_codes(reference):
    _require_columns(reference, ["Standort_ID", "Profil_WZ_Code"], "Profile reference")
    ref_codes = reference[["Standort_ID", "Profil_WZ_Code"]].apply(_clean)
    if ref_codes["Standort_ID"].eq("").any() or ref_codes["Standort_ID"].duplicated().any():
        raise ValueError("Profile reference must have exactly one row per profile reference site ID.")
    return ref_codes.set_index("Standort_ID")["Profil_WZ_Code"]


def match_profile_reference(potentials, reference):
    """Show WZ code candidates from the profile reference without treating any reference code as approved."""
    _require_columns(potentials, [SITE_ID, PROFILE_REFERENCE_SITE_ID], "PfA site assignments")
    links = potentials[[SITE_ID, PROFILE_REFERENCE_SITE_ID]].drop_duplicates().copy()
    links["_code"] = links[PROFILE_REFERENCE_SITE_ID].map(_profile_reference_codes(reference)).fillna("")
    links["_split"] = links[PROFILE_REFERENCE_SITE_ID].duplicated(keep=False)
    comparisons = []
    for site_id, group in links.groupby(SITE_ID, sort=False):
        codes = sorted(set(group["_code"]) - {""})
        if not codes:
            state = PROFILE_REFERENCE_MISSING
        elif len(codes) > 1:
            state = "WIDERSPRUCH"
        elif group["_split"].any():
            state = "ALTE_ID_AUFGETEILT"
        elif group["_code"].eq("").any():
            state = "TEILABDECKUNG"
        else:
            state = PROFILE_REFERENCE_MATCH
        comparisons.append((site_id, " | ".join(codes), state))
    return pd.DataFrame(comparisons, columns=[SITE_ID, HINT, HINT_STATUS])


def _iat_address_key(company, street, postal, city):
    street, number = _parse_street(_key_value(street))
    street = re.sub(r"str\.$|\bstr$", "strasse", street)
    postal = _key_value(postal)
    if not re.fullmatch(r"[0-9]{1,5}", postal) or int(postal) == 0:
        postal = ""
    else:
        postal = postal.zfill(5)
    key = (_key_value(company), street, number, postal, _key_value(city))
    return key if all(key) else None


def _wz_units(potentials):
    fields = ["Firmenname", STREET, "PLZ", "Ort"]
    sites = _clean(potentials[SITE_ID])
    units = pd.DataFrame({WZ_UNIT_ID: sites, OPERATOR_HINT: "", OPERATOR_SOURCE: ""}, index=potentials.index)
    if not set(fields).issubset(potentials.columns):
        return units

    rules = {
        _iat_address_key(company, *address): (suffix, hint)
        for company, suffix, hint in _PALM_OPERATORS
        for address in _PALM_SITES
    }
    matched_companies = potentials[fields[0]].map(_key_value).isin({key[0] for key in rules})
    positions = matched_companies.to_numpy().nonzero()[0]
    for pos, parts in zip(positions, potentials.loc[matched_companies, fields].itertuples(index=False, name=None)):
        if match := rules.get(_iat_address_key(*parts)):
            suffix, hint = match
            units.iloc[pos] = f"{sites.iloc[pos]}_{suffix}", hint, _PALM_SOURCE
    return units


def compare_iat(potentials, reference):
    """Attach IAT sector and product hints to one-to-one company/address matches.

    Input: the Institut Arbeit und Technik (IAT) workbook Final_Dataset_070825.
    Dataset context: https://www.iat.eu/media/forschung_aktuell_2025-09.pdf
    These fields are classification hints, not official WZ codes.
    """
    source_fields = ["Firmenname", STREET, "PLZ", "Ort"]
    ref_fields = ["USER_UniqueID", "CompanyName", "USER_Address", "Postal", "USER_Sector", "USER_Goods"]
    _require_columns(potentials, [SITE_ID, *source_fields], "PfA site assignments for IAT")
    _require_columns(reference, ref_fields, "IAT reference")

    ref = reference[ref_fields].apply(_clean).rename(
        columns={"USER_UniqueID": IAT_ID, "USER_Sector": IAT_SECTOR, "USER_Goods": IAT_GOODS})
    if ref[IAT_ID].eq("").any() or ref[IAT_ID].duplicated().any():
        raise ValueError("IAT reference IDs must be nonempty and unique.")
    addresses = ref["USER_Address"].str.split(";", n=2, expand=True).reindex(columns=range(3)).fillna("")
    postal = ref["Postal"].where(ref["Postal"].ne(""), addresses[1])
    ref["_key"] = [_iat_address_key(*parts) for parts in zip(ref["CompanyName"], addresses[0], postal, addresses[2])]
    sites = potentials[[SITE_ID, *source_fields]].drop_duplicates().copy()
    sites["_key"] = [_iat_address_key(*parts) for parts in sites[source_fields].itertuples(index=False, name=None)]

    fields = [IAT_ID, IAT_SECTOR, IAT_GOODS]
    links = sites.loc[sites["_key"].notna(), [SITE_ID, "_key"]].merge(
        ref.loc[ref["_key"].notna(), ["_key", *fields]], on="_key",
    ).drop_duplicates([SITE_ID, IAT_ID])
    unique = links.loc[~links.duplicated(SITE_ID, keep=False) & ~links.duplicated(IAT_ID, keep=False)]
    result = sites[[SITE_ID]].drop_duplicates().merge(unique[[SITE_ID, *fields]], on=SITE_ID, how="left")
    result[fields] = result[fields].fillna("")
    result[IAT_STATUS] = IAT_MISSING
    result.loc[result[SITE_ID].isin(links[SITE_ID]), IAT_STATUS] = IAT_AMBIGUOUS
    result.loc[result[IAT_ID].ne(""), IAT_STATUS] = IAT_MATCH
    return result


def build_wz_assignment_table(potentials, *, profile_reference=None, iat_reference=None):
    """Create a WZ assignment table with optional profile-group and IAT hints."""
    _require_columns(potentials, [SITE_ID, HEAT], "PfA site assignments")
    if _clean(potentials[SITE_ID]).eq("").any():
        raise ValueError("PfA potential rows must have a nonempty site ID.")

    context = potentials.assign(Adresse=potentials.reindex(columns=[STREET, "PLZ", "Ort"]).apply(
        _clean).agg(" ".join, axis=1).str.strip())
    units = _wz_units(potentials)
    context[[WZ_UNIT_ID, *OPERATOR_FIELDS]] = units.to_numpy()
    context["_heat"] = _positive_heat(context[HEAT])
    grouped = context.groupby(WZ_UNIT_ID, sort=False)
    assignments = grouped.size().to_frame("Anzahl_Potenziale")
    assignments[SITE_ID] = grouped[SITE_ID].first()
    assignments[ASSIGNMENT_HEAT] = grouped["_heat"].sum(min_count=1)
    assignments[OPERATOR_FIELDS] = grouped[OPERATOR_FIELDS].first()
    for column, label in SITE_CONTEXT.items():
        if column in context:
            assignments[label] = grouped[column].agg(_distinct_text)
    assignments[CODE], assignments[STATUS], assignments[EVIDENCE] = "", OPEN, ""
    assignments = assignments.reset_index()
    comparison = potentials.assign(**{SITE_ID: units[WZ_UNIT_ID].to_numpy()})
    if profile_reference is not None:
        matches = match_profile_reference(comparison, profile_reference).rename(columns={SITE_ID: WZ_UNIT_ID})
        assignments = assignments.merge(matches, on=WZ_UNIT_ID, validate="one_to_one")
    if iat_reference is not None:
        matches = compare_iat(comparison, iat_reference).rename(columns={SITE_ID: WZ_UNIT_ID})
        assignments = assignments.merge(matches, on=WZ_UNIT_ID, validate="one_to_one")
        priority = assignments[IAT_GOODS].ne("")
        if HINT_STATUS in assignments:
            priority &= assignments[HINT_STATUS].eq(PROFILE_REFERENCE_MISSING)
        assignments[WZ_PRIORITY] = ""
        assignments.loc[priority, WZ_PRIORITY] = IAT_PRIORITY
        return assignments.sort_values([WZ_PRIORITY, ASSIGNMENT_HEAT], ascending=False, kind="stable").reset_index(drop=True)
    return assignments.sort_values(ASSIGNMENT_HEAT, ascending=False, kind="stable").reset_index(drop=True)


def industry_hint_coverage(potentials, assignments, *, profile_reference=None):
    """Compare positive reported heat on the same input; hints are not final WZ codes."""
    heat = _positive_heat(potentials[HEAT])
    total = heat.sum()
    covered = {"PFA_GESAMT": pd.Series(True, index=potentials.index)}
    key = WZ_UNIT_ID if WZ_UNIT_ID in assignments else SITE_ID
    units = _wz_units(potentials)[key] if key == WZ_UNIT_ID else potentials[SITE_ID]
    if profile_reference is not None:
        code = potentials[PROFILE_REFERENCE_SITE_ID].map(_profile_reference_codes(profile_reference)).fillna("")
        covered["WZ_CODE_IN_PROFILREFERENZ"] = code.ne("")
    if HINT_STATUS in assignments:
        profile_match = units.isin(assignments.loc[assignments[HINT_STATUS].eq(PROFILE_REFERENCE_MATCH), key])
        covered["EINDEUTIGER_WZ_HINWEIS"] = profile_match
    if IAT_STATUS in assignments:
        iat = assignments[IAT_STATUS].eq(IAT_MATCH) & (assignments[IAT_SECTOR].ne("") | assignments[IAT_GOODS].ne(""))
        if HINT_STATUS in assignments:
            iat &= assignments[HINT_STATUS].eq(PROFILE_REFERENCE_MISSING)
        iat = units.isin(assignments.loc[iat, key])
        covered["IAT_ERGAENZUNG"] = iat
        covered["BRANCHENHINWEIS_MIT_IAT"] = iat | covered.get("EINDEUTIGER_WZ_HINWEIS", False)
    if OPERATOR_HINT in assignments:
        from_references = covered.get("BRANCHENHINWEIS_MIT_IAT", covered.get("EINDEUTIGER_WZ_HINWEIS", False))
        operator = units.isin(assignments.loc[assignments[OPERATOR_HINT].ne(""), key])
        covered["BETREIBERBELEGT_ZUSAETZLICH"] = operator & ~from_references
        covered["BRANCHENHINWEIS_GESAMT"] = operator | from_references
    rows = [(label, int(mask.sum()), heat[mask].sum(), 100 * heat[mask].sum() / total if total > 0 else float("nan"))
            for label, mask in covered.items()]
    return pd.DataFrame(rows, columns=["Datenbasis", "Potenziale", ASSIGNMENT_HEAT, "Anteil_Jahreswaerme_pct"])


def apply_wz_assignments(potentials, assignments, catalog):
    """Attach WZ assignments without changing or dropping any potential rows."""
    _require_columns(potentials, [SITE_ID], "PfA site assignments")
    units = _wz_units(potentials)
    key = WZ_UNIT_ID if WZ_UNIT_ID in assignments else SITE_ID
    _require_columns(assignments, [key, *ASSIGNMENT_FIELDS], "WZ assignment table")
    decisions = assignments[[key, *ASSIGNMENT_FIELDS]].apply(_clean)
    decisions = decisions.loc[decisions.ne("").any(axis=1)].copy()
    if decisions[key].eq("").any() or decisions[key].duplicated().any():
        raise ValueError("WZ assignment table must have a nonempty, unique ID for each classification unit.")
    unit_id = units[WZ_UNIT_ID]
    if key == SITE_ID:
        physical_site = _clean(potentials[SITE_ID])
        split_sites = physical_site[unit_id.ne(physical_site)]
        split_rows = decisions[key].isin(split_sites)
        if (split_rows & (decisions[CODE].ne("") | ~decisions[STATUS].str.upper().isin(["", OPEN])
                          | decisions[EVIDENCE].ne(""))).any():
            raise ValueError("Export the WZ assignment table again and assign separate codes at mixed-operator sites.")
        decisions = decisions.loc[~split_rows].copy()
    if unknown := set(decisions[key]).difference(unit_id):
        raise ValueError(f"WZ assignment table contains unknown classification IDs: {', '.join(sorted(unknown)[:5])}.")

    levels, titles = [], []
    decisions[STATUS] = decisions[STATUS].str.upper().replace("", OPEN)
    decisions[CODE] = decisions[CODE].str.upper()
    for site, code, status, evidence in decisions.itertuples(index=False, name=None):
        if status == OPEN and not code:
            levels.append(pd.NA)
            titles.append("")
            continue
        if status not in {CONFIRMED, BROAD} or not code or not evidence:
            raise ValueError(f"{site}: use {OPEN} without a code, or assign a code with status and evidence.")
        if code not in catalog:
            raise ValueError(f"{site}: {code!r} is not in the WZ 2025 catalogue.")
        level, title = catalog[code]
        if (level <= 2) != (status == BROAD):
            raise ValueError(f"{site}: use {BROAD} for levels 1-2 and {CONFIRMED} for levels 3-5.")
        levels.append(level)
        titles.append(title)

    decisions[LEVEL] = pd.array(levels, dtype="Int64")
    decisions[TITLE] = titles
    decisions = decisions.set_index(key)
    result = potentials.copy()
    result[[WZ_UNIT_ID, *OPERATOR_FIELDS]] = units.to_numpy()
    for field, default in ((CODE, ""), (STATUS, OPEN), (EVIDENCE, ""), (TITLE, "")):
        result[field] = unit_id.map(decisions[field]).fillna(default)
    result[LEVEL] = unit_id.map(decisions[LEVEL]).astype("Int64")
    if set(IAT_FIELDS).issubset(assignments.columns):
        hints = assignments[[key, *IAT_FIELDS]].apply(_clean).set_index(key)
        hints = hints.loc[hints.index.isin(decisions.index)]
        for field in IAT_FIELDS:
            result[field] = unit_id.map(hints[field]).fillna("")
    return result


def wz_coverage(potentials):
    """Count sites and sum reported heat by classification status."""
    _require_columns(potentials, [SITE_ID, STATUS, HEAT], "Classified PfA potentials")
    raw_heat = pd.to_numeric(_clean(potentials[HEAT]).str.replace(",", ".", regex=False), errors="coerce")
    report = potentials.assign(_heat=raw_heat).groupby(STATUS)
    summary = report[SITE_ID].nunique().rename("Standorte").to_frame()
    if WZ_UNIT_ID in potentials:
        summary["WZ_Einheiten"] = report[WZ_UNIT_ID].nunique()
    summary["Jahreswaerme_kWh_a"] = report["_heat"].sum(min_count=1)
    summary["Potenziale_ohne_Zahlenwert"] = report["_heat"].size() - report["_heat"].count()
    return summary.reindex([CONFIRMED, BROAD, OPEN], fill_value=0)


def _export_assignment_table(assignments, path):
    with path.open("xb") as output, pd.ExcelWriter(output, engine="openpyxl") as writer:
        assignments.to_excel(writer, sheet_name=ASSIGNMENT_SHEET, index=False, freeze_panes=(1, 1))
        sheet = writer.sheets[ASSIGNMENT_SHEET]
        sheet.auto_filter.ref = sheet.dimensions
        code_column = assignments.columns.get_loc(CODE) + 1
        for row in sheet.iter_rows(min_row=2):
            for cell in row:
                if cell.data_type == "f":
                    cell.data_type = "s"
            row[code_column - 1].number_format = "@"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("export", help="Create the WZ assignment workbook")
    export.add_argument("potentials", type=Path, help="PfA CSV with site IDs from pfa_sites")
    export.add_argument("output", type=Path, help="New XLSX file")
    export.add_argument("--profile-groups", type=Path, nargs="?", const=DEFAULT_PROFILE_GROUPS,
                        help="Include profile-group hints (default with no path: waste_heat/inputs)")
    export.add_argument("--iat", type=Path, nargs="?", const=DEFAULT_IAT_WORKBOOK,
                        help="Include IAT sector and product hints (default with no path: waste_heat/inputs)")
    apply = commands.add_parser("apply", help="Validate the WZ assignments and write the enriched CSV")
    apply.add_argument("potentials", type=Path, help="PfA CSV with site IDs from pfa_sites")
    apply.add_argument("assignments", type=Path, help="Edited WZ_Pruefung XLSX")
    apply.add_argument("catalog", type=Path, nargs="?", default=DEFAULT_WZ_CATALOG,
                       help="Official WZ 2025 Gliederung CSV or ZIP (default: waste_heat/inputs)")
    apply.add_argument("output", type=Path, help="New CSV with one row per original potential")
    args = parser.parse_args()

    potentials = _read_csv(args.potentials)
    if args.command == "export":
        reference = (pd.read_excel(args.profile_groups, sheet_name="_Datenbasis", dtype=str, keep_default_na=False)
                     if args.profile_groups else None)
        iat = (pd.read_excel(args.iat, sheet_name=IAT_SHEET, dtype=str, keep_default_na=False)
               if args.iat else None)
        assignments = build_wz_assignment_table(potentials, profile_reference=reference, iat_reference=iat)
        _export_assignment_table(assignments, args.output)
        print(f"{len(assignments)} classification units at {assignments[SITE_ID].nunique()} sites.")
        print(industry_hint_coverage(potentials, assignments, profile_reference=reference).to_string(index=False))
    else:
        assignments = pd.read_excel(args.assignments, sheet_name=ASSIGNMENT_SHEET, dtype=str, keep_default_na=False)
        result = apply_wz_assignments(potentials, assignments, load_wz_catalog(args.catalog))
        result.to_csv(args.output, sep=";", encoding="utf-8-sig", index=False, mode="x")
        print(wz_coverage(result).to_string())


if __name__ == "__main__":
    main()
