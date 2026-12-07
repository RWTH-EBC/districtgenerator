"""Assign PfA potential rows to sites without combining the potential records."""

import argparse
import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

import pandas as pd


PFA_SHEET = "Abw\xe4rmepotentiale"
STREET = "Stra\xdfe und Hausnummer"
SITE_ID = "Klassifikations_ID"
PROFILE_REFERENCE_SITE_ID = "Profilreferenz_Standort_ID"
AUTO_ID = "Klassifikations_ID_Adresse"
REASON = "Standortzuordnung"
MERGE_GROUP = "Standortverbund_Gruppe"
EVIDENCE = "Standortverbund_Begruendung"

EXACT_ADDRESS = "UNTERNEHMEN_ADRESSE"
NAMED_VARIANT = "WERKSNAME_HAUSNUMMERNVARIANTE"
PROVISIONAL_NAME = "VORLAEUFIG_WERKSNAME_OHNE_HAUSNUMMER"
INCOMPLETE = "EINZELZEILE_UNVOLLSTAENDIG"
CONFIRMED_MERGE = "BELEGTER_STANDORTVERBUND"

_NUMBER = r"\d+\s*[a-z]?"
_HOUSE_NUMBER = re.compile(
    rf"(.+?)(?:\s+|(?<=\.))({_NUMBER}(?:(?:\s*[-/]\s*{_NUMBER})|(?:\s*\+\s*{_NUMBER})+)?)$",
    re.ASCII,
)
_LETTER_SUFFIX = re.compile(r"(\d+)[a-z]", re.ASCII)
_DASHES = str.maketrans({char: "-" for char in "\u2010\u2011\u2013\u2014\u2212"})
_MISSING = {"", "-", "--", "nan", "n/a", "k.a.", "k. a.", "unbekannt", "keine angabe"}
_GENERIC_SITE_NAMES = {
    "anlage", "betrieb", "betriebsgelaende", "betriebsgel\xe4nde", "hauptsitz", "hauptstandort",
    "hauptwerk", "lager", "niederlassung", "produktion", "produktionsstandort", "produktionswerk",
    "standort", "verwaltung", "werk", "werkstandort", "zentrale",
}


def _key_value(value):
    if pd.isna(value):
        return ""
    text = unicodedata.normalize("NFKC", str(value)).replace("\u200b", "")
    return " ".join(text.split()).casefold()


def _site_id(key):
    # The digest is an identifier only, not a security check.
    return "ST_" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:12].upper()


def _key_id(*parts):
    return _site_id(json.dumps(parts, ensure_ascii=False))


def _parse_street(street):
    street = street.translate(_DASHES)
    street = re.sub(r"(\d(?:\s*[a-z])?)\s*[,;.]+$", r"\1", street)
    match = _HOUSE_NUMBER.fullmatch(street)
    if match is None:
        return street, ""
    street_name, house_number = match.groups()
    # Do not treat an unsupported list such as 'Street 10, 12' as street 'Street 10,'.
    if re.search(r"\d\s*[,;/+&-]\s*$", street_name):
        return street, ""
    house_number = house_number.replace(" ", "")
    return street_name, "+".join(sorted(house_number.split("+")))


def _address_scope(company, street, postcode, city):
    return (company not in _MISSING and city not in _MISSING and postcode != "00000"
            and re.fullmatch(r"[0-9]{5}", postcode) is not None and street not in _MISSING
            and any(char.isalpha() for char in street))


def _specific_site_name(name, company, company_name, city):
    return (name not in _MISSING | _GENERIC_SITE_NAMES and name not in {company, company_name, city}
            and any(char.isalpha() for char in name))


def _merge_named_variants(rows, address_details):
    blocked = set(rows.loc[rows[REASON].eq(CONFIRMED_MERGE), AUTO_ID])
    by_scope = defaultdict(dict)
    for site_id, (scope, number, names, specific_names) in address_details.items():
        if site_id not in blocked and len(names) == 1 and names == specific_names:
            by_scope[(*scope, next(iter(names)))][number] = site_id

    replacements = {}
    for number_to_id in by_scope.values():
        neighbors = defaultdict(set)
        for number, site_id in number_to_id.items():
            suffix = _LETTER_SUFFIX.fullmatch(number)
            # Explicit lists can link to their listed numbers, but ranges cannot.
            alternatives = number.split("+") if "+" in number else [suffix[1]] if suffix else []
            for other in alternatives:
                if other != number and other in number_to_id:
                    other_id = number_to_id[other]
                    neighbors[site_id].add(other_id)
                    neighbors[other_id].add(site_id)

        for site_id in neighbors:
            if site_id in replacements:
                continue
            linked = {site_id}
            pending = [site_id]
            while pending:
                adjacent = neighbors[pending.pop()] - linked
                linked.update(adjacent)
                pending.extend(adjacent)
            merged_id = _key_id("pfa-named-address-variants", *sorted(linked))
            replacements.update(dict.fromkeys(linked, merged_id))

    is_merged = rows[AUTO_ID].isin(replacements)
    rows.loc[is_merged, SITE_ID] = rows.loc[is_merged, AUTO_ID].map(replacements)
    rows.loc[is_merged, REASON] = NAMED_VARIANT


def _apply_confirmed_merges(rows, companies, merges):
    required = {AUTO_ID, MERGE_GROUP, EVIDENCE}
    if missing := required.difference(merges.columns):
        raise ValueError(f"Confirmed PfA merges are missing columns: {', '.join(sorted(missing))}.")

    decisions = merges[[AUTO_ID, MERGE_GROUP, EVIDENCE]].fillna("")
    decisions = decisions.apply(lambda column: column.astype(str).str.strip())
    if decisions[AUTO_ID].duplicated().any() or decisions[MERGE_GROUP].eq("").any():
        raise ValueError("Each PfA site may occur once and must have a merge group.")

    company_by_site = dict(zip(rows[AUTO_ID], companies))
    replacements = {}
    for group, members in decisions.groupby(MERGE_GROUP):
        site_ids = sorted(members[AUTO_ID])
        if len(site_ids) < 2 or not members[EVIDENCE].map(lambda v: _key_value(v) not in _MISSING).any():
            raise ValueError(f"PfA merge {group!r} needs at least two sites and documented evidence.")
        if unknown := set(site_ids).difference(company_by_site):
            raise ValueError(f"PfA merge {group!r} contains unknown site IDs: {', '.join(sorted(unknown))}.")
        company_ids = {company_by_site[site_id] for site_id in site_ids}
        if len(company_ids) != 1 or company_ids.intersection(_MISSING):
            raise ValueError(f"PfA merge {group!r} must refer to one known company.")

        merged_id = _key_id("pfa-confirmed-merge", *site_ids)
        replacements.update(dict.fromkeys(site_ids, merged_id))

    is_merged = rows[AUTO_ID].isin(replacements)
    rows.loc[is_merged, SITE_ID] = rows.loc[is_merged, AUTO_ID].map(replacements)
    rows.loc[is_merged, REASON] = CONFIRMED_MERGE


def assign_pfa_sites(potentials, *, confirmed_merges=None):
    """Attach site IDs to each potential in a BfEE Platform for Waste Heat export.

    Source and export format: https://www.bfee-online.de/pfa

    The profile-reference ID uses the normalized company ID, site name, street,
    postcode and town to join the profile grouping workbook. Physical site IDs
    use the parsed address. Missing house numbers may be grouped by site name;
    other incomplete addresses receive individual IDs scoped to that export.
    PfA Excel records begin at row 3. Optional site merges use AUTO_ID,
    MERGE_GROUP and EVIDENCE columns.
    """
    rows = potentials.copy()
    rows.columns = [" ".join(str(column).split()) for column in rows.columns]
    rows = rows.rename(columns={
        "Unternehmens- ID": "Unternehmens_ID", "Unternehmens-ID": "Unternehmens_ID",
        "Melde- ID": "Melde_ID", "Melde-ID": "Melde_ID",
    })
    if not rows.columns.is_unique:
        raise ValueError("PfA column names are not unique after normalization.")

    reference_key_columns = ["Unternehmens_ID", "Standortname", STREET, "PLZ", "Ort"]
    if missing := set(reference_key_columns + ["Melde_ID"]).difference(rows.columns):
        raise ValueError(f"PfA data is missing columns: {', '.join(sorted(missing))}.")

    rows["Originaldatensatz_ID"] = range(1, len(rows) + 1)
    rows["Original_Excel_Zeile"] = rows["Originaldatensatz_ID"] + 2

    reference_site_ids, site_ids, reasons, companies = [], [], [], []
    address_details = {}
    company_names = rows.get("Firmenname", pd.Series("", index=rows.index))
    for row_number, (raw_key, company_name) in enumerate(
        zip(rows[reference_key_columns].itertuples(index=False, name=None), company_names), start=3
    ):
        normalized = tuple(map(_key_value, raw_key))
        reference_site_ids.append(_site_id("||".join(normalized)))
        company, name, raw_street, postcode, city = normalized
        companies.append(company)
        street, number = _parse_street(raw_street)
        valid_scope = _address_scope(company, street, postcode, city)
        has_site_name = _specific_site_name(name, company, _key_value(company_name), city)
        scope = company, street, postcode, city
        if valid_scope and number:
            site_id = _key_id("pfa-company-address", company, street, number, postcode, city)
            reason = EXACT_ADDRESS
            _, _, names, specific_names = address_details.setdefault(site_id, (scope, number, set(), set()))
            if name not in _MISSING:
                names.add(name)
            if has_site_name:
                specific_names.add(name)
        elif valid_scope and has_site_name and not any(char.isdigit() for char in street):
            site_id = _key_id("pfa-provisional-site-name", *scope, name)
            reason = PROVISIONAL_NAME
        else:
            site_id = _key_id("pfa-single-row", row_number, company, raw_street, postcode, city)
            reason = INCOMPLETE
        site_ids.append(site_id)
        reasons.append(reason)

    rows[PROFILE_REFERENCE_SITE_ID] = reference_site_ids
    rows[AUTO_ID] = site_ids
    rows[SITE_ID] = site_ids
    rows[REASON] = reasons
    if confirmed_merges is not None:
        _apply_confirmed_merges(rows, companies, confirmed_merges)
    _merge_named_variants(rows, address_details)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="Original PfA Excel export")
    parser.add_argument("output", type=Path, help="New semicolon-separated CSV with site assignments")
    parser.add_argument("--confirmed-merges", type=Path, help="Optional semicolon-separated CSV of documented merges")
    args = parser.parse_args()

    data = pd.read_excel(args.input, sheet_name=PFA_SHEET, header=1, dtype=str, keep_default_na=False)
    merges = None
    if args.confirmed_merges is not None:
        merges = pd.read_csv(args.confirmed_merges, sep=";", dtype=str, keep_default_na=False)
    result = assign_pfa_sites(data, confirmed_merges=merges)
    result.to_csv(args.output, sep=";", encoding="utf-8-sig", index=False, mode="x")
    print(f"{len(result)} potentials assigned to {result[SITE_ID].nunique()} sites.")


if __name__ == "__main__":
    main()
