#!/usr/bin/env python3
"""Download and validate the dashboard's official source data."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import sys
import tempfile
import zipfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import geopandas as gpd
import pandas as pd
import shapely
from shapely.geometry import GeometryCollection, MultiPolygon, Polygon


ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"
PROCESSED_DIR = ROOT / "data" / "processed"
MANIFEST_PATH = ROOT / "data" / "source_manifest.json"
REPORT_PATH = ROOT / "data" / "validation_report.json"
TARGET_CRS = "EPSG:31370"
GTFS_TERMS_URL = "https://data.belgianmobility.io/en/terms.html"
POPULATION_CROSS_CHECK_URL = (
    "https://statbel.fgov.be/en/news/01-january-2025-belgium-had-11825551-inhabitants-0"
)
POPULATION_CROSS_CHECK_TOTAL = 11_825_551
NON_GEOCODABLE_PATH = PROCESSED_DIR / "population_2025_non_geocodable.csv"

SOURCES: dict[str, dict[str, str]] = {
    "statbel_population_2025_new": {
        "filename": "statbel_population_2025_new.zip",
        "page_url": "https://statbel.fgov.be/en/open-data/population-statistical-sector-12",
        "download_url": "https://statbel.fgov.be/sites/default/files/files/opendata/bevolking/sectoren/OPENDATA_SECTOREN_2025_NEW.zip",
        "metadata_url": "https://statbel.fgov.be/sites/default/files/files/opendata/bevolking/sectoren/Columns%20description2020.xlsx",
        "metadata_note": "Official linked column description; it documents CD_SECTOR and validity fields, but its older POPULATION field name differs from the 2025 TOTAL field.",
        "national_cross_check_url": POPULATION_CROSS_CHECK_URL,
        "license": "Statbel Open Data License; the population ZIP contains no separate license document, so its application is not independently confirmed.",
        "attribution": "Statbel, Population by Statistical sector, 2025 New",
    },
    "statbel_sectors_2025_epsg31370": {
        "filename": "statbel_sectors_2025_epsg31370.geojson.zip",
        "page_url": "https://statbel.fgov.be/en/open-data/statistical-sectors-2025",
        "download_url": "https://statbel.fgov.be/sites/default/files/files/opendata/Statistische%20sectoren/sh_statbel_statistical_sectors_31370_20250101.geojson.zip",
        "metadata_url": "https://statbel.fgov.be/sites/default/files/files/opendata/Statistische%20sectoren/Columns%20description_STAT_SECTORS25.xlsx",
        "metadata_note": "The ZIP also contains the official English explanatory note and Statbel Open Data License documents.",
        "license": "Statbel Open Data License included in the boundary ZIP; attribution of source and last-update date is required.",
        "attribution": "Statbel, Statistical sectors 2025, Belgian Lambert 1972",
    },
    "gtfs_delijn": {
        "filename": "gtfs_delijn.zip",
        "page_url": "https://data.belgianmobility.io/en/data.html",
        "download_url": "https://api-management-discovery-production.azure-api.net/api/gtfs/feed/delijn/static",
        "license": "Creative Commons Attribution 4.0 International (CC BY 4.0)",
        "attribution": "De Lijn – Belgian Mobility Open Data – feed update date",
    },
    "gtfs_stibmivb": {
        "filename": "gtfs_stibmivb.zip",
        "page_url": "https://data.belgianmobility.io/en/data.html",
        "download_url": "https://api-management-discovery-production.azure-api.net/api/gtfs/feed/stibmivb/static",
        "license": "Creative Commons Attribution 4.0 International (CC BY 4.0)",
        "attribution": "STIB-MIVB – Belgian Mobility Open Data – feed update date",
    },
    "gtfs_tec": {
        "filename": "gtfs_tec.zip",
        "page_url": "https://data.belgianmobility.io/en/data.html",
        "download_url": "https://api-management-discovery-production.azure-api.net/api/gtfs/feed/tec/static",
        "license": "Creative Commons Attribution 4.0 International (CC BY 4.0)",
        "attribution": "LETEC – Belgian Mobility Open Data – feed update date",
    },
    "gtfs_nmbssncb": {
        "filename": "gtfs_nmbssncb.zip",
        "page_url": "https://data.belgianmobility.io/en/data.html",
        "download_url": "https://api-management-discovery-production.azure-api.net/api/gtfs/feed/nmbssncb/static",
        "license": "Creative Commons Attribution 4.0 International (CC BY 4.0)",
        "attribution": "NMBS-SNCB – Belgian Mobility Open Data – feed update date",
    },
}


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_record(source_id: str, path: Path, headers: dict[str, str] | None = None) -> dict[str, Any]:
    source = SOURCES[source_id]
    return {
        "source_id": source_id,
        "status": "present_local_archive",
        "source_page_url": source["page_url"],
        "download_url": source["download_url"],
        "metadata_url": source.get("metadata_url"),
        "metadata_note": source.get("metadata_note"),
        "national_cross_check_url": source.get("national_cross_check_url"),
        "local_file": str(path.relative_to(ROOT)),
        "size_bytes": path.stat().st_size,
        "sha256": file_sha256(path),
        "file_timestamp_utc": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(timespec="seconds"),
        "http_last_modified": (headers or {}).get("Last-Modified"),
        "http_etag": (headers or {}).get("ETag"),
        "license": source["license"],
        "attribution": source["attribution"],
    }


def download_archive(source_id: str, force: bool) -> dict[str, Any]:
    source = SOURCES[source_id]
    target = RAW_DIR / source["filename"]
    if target.exists() and not force:
        if not zipfile.is_zipfile(target):
            raise RuntimeError(f"{target} exists but is not a valid ZIP; it was left unchanged.")
        return file_record(source_id, target)

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".part")
    temporary.unlink(missing_ok=True)
    request = Request(
        source["download_url"],
        headers={"User-Agent": "Belgium-Transport-Accessibility-Dashboard data-ingestion script"},
    )
    try:
        with urlopen(request, timeout=300) as response, temporary.open("wb") as output:
            response_headers = dict(response.headers.items())
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                output.write(chunk)
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        temporary.unlink(missing_ok=True)
        raise RuntimeError(f"Download failed for {source_id} ({source['download_url']}): {exc}") from exc

    if not zipfile.is_zipfile(temporary):
        with temporary.open("rb") as response:
            preview = response.read(100).decode("utf-8", errors="replace").replace("\n", " ")
        temporary.unlink(missing_ok=True)
        raise RuntimeError(
            f"{source_id} returned a non-ZIP response; no retry or alternate endpoint was attempted. "
            f"Response preview: {preview!r}"
        )

    temporary.replace(target)
    record = file_record(source_id, target, response_headers)
    record["status"] = "downloaded_in_this_run"
    return record


def archive_members(path: Path) -> list[str]:
    with zipfile.ZipFile(path) as archive:
        return [name for name in archive.namelist() if not name.endswith("/")]


def read_population_table(path: Path) -> tuple[pd.DataFrame, dict[str, Any]]:
    with zipfile.ZipFile(path) as archive:
        candidates = [
            name for name in archive.namelist()
            if name.lower().endswith((".txt", ".csv"))
        ]
        if len(candidates) != 1:
            raise ValueError(f"Expected one population TXT/CSV table; found {candidates}")
        member = candidates[0]
        content = archive.read(member)

    encoding = "utf-8-sig"
    try:
        text = content.decode(encoding)
    except UnicodeDecodeError:
        encoding = "cp1252"
        text = content.decode(encoding)
    sample = text[:8192]
    try:
        delimiter = csv.Sniffer().sniff(sample, delimiters="\t;,|").delimiter
    except csv.Error as exc:
        raise ValueError("Could not identify the population table delimiter from its contents.") from exc
    frame = pd.read_csv(
        io.BytesIO(content),
        sep=delimiter,
        dtype=str,
        encoding=encoding,
        keep_default_na=False,
    )
    return frame, {"member": member, "encoding": encoding, "delimiter": repr(delimiter)}


def missing_by_column(frame: pd.DataFrame) -> dict[str, int]:
    return {
        str(column): int((frame[column].isna() | frame[column].astype(str).str.strip().eq("")).sum())
        for column in frame.columns
    }


def table_summary(frame: pd.DataFrame) -> dict[str, Any]:
    return {
        "rows": int(len(frame)),
        "columns": [str(column) for column in frame.columns],
        "missing_values_by_column": missing_by_column(frame),
        "duplicate_full_rows": int(frame.duplicated().sum()),
    }


def key_candidates(columns: list[Any]) -> list[str]:
    result = []
    for column in columns:
        normalized = re.sub(r"[^a-z0-9]", "", str(column).lower())
        if any(token in normalized for token in ("sector", "secteur", "statsec")) or re.fullmatch(r"cs\d+", normalized):
            if not any(token in normalized for token in ("name", "label", "libelle", "nom")):
                result.append(str(column))
    return result


def normalized_codes(series: pd.Series) -> set[str]:
    return {
        str(value).strip().upper()
        for value in series
        if pd.notna(value) and str(value).strip()
    }


def sector_join_report(population: pd.DataFrame, sectors: gpd.GeoDataFrame) -> dict[str, Any]:
    pop_candidates = key_candidates(list(population.columns))
    sector_candidates = key_candidates(list(sectors.columns))
    options = []
    for pop_column in pop_candidates:
        pop_codes = normalized_codes(population[pop_column])
        for sector_column in sector_candidates:
            sector_codes = normalized_codes(sectors[sector_column])
            if not pop_codes or not sector_codes:
                continue
            matched = pop_codes & sector_codes
            population_values = population[pop_column].astype(str).str.strip()
            sector_values = sectors[sector_column].astype(str).str.strip()
            options.append({
                "population_column": pop_column,
                "sector_column": sector_column,
                "population_unique_codes": len(pop_codes),
                "sector_unique_codes": len(sector_codes),
                "matched_unique_codes": len(matched),
                "population_duplicate_sector_code_rows": int(population_values[population_values.ne("")].duplicated().sum()),
                "sector_duplicate_sector_code_rows": int(sector_values[sector_values.ne("")].duplicated().sum()),
                "population_match_rate": len(matched) / len(pop_codes),
                "sector_match_rate": len(matched) / len(sector_codes),
            })
    if not options:
        return {
            "status": "no_candidate_code_columns",
            "population_candidate_columns": pop_candidates,
            "sector_candidate_columns": sector_candidates,
        }

    best_score = max((item["sector_match_rate"], item["population_match_rate"], item["matched_unique_codes"]) for item in options)
    best = [item for item in options if (
        item["sector_match_rate"], item["population_match_rate"], item["matched_unique_codes"]
    ) == best_score]
    if len(best) != 1:
        return {"status": "ambiguous_code_columns", "best_candidates": best}

    selected = best[0]
    population_column = selected["population_column"]
    sector_column = selected["sector_column"]
    population_codes = population[population_column].astype(str).str.strip().str.upper()
    sector_codes = sectors[sector_column].astype(str).str.strip().str.upper()
    sector_code_set = set(sector_codes)
    unmatched_mask = ~population_codes.isin(sector_code_set)
    unmatched_rows = population.loc[unmatched_mask].copy()
    unmatched_codes = sorted(set(population_codes.loc[unmatched_mask]))

    code_patterns = Counter(
        "five digits + ZZZZ" if re.fullmatch(r"\d{5}ZZZZ", code) else f"length {len(code)}; suffix {code[-4:]}"
        for code in unmatched_codes
    )
    description_columns = [
        column for column in population.columns
        if str(column).lower() in {"tx_descr_sector_nl", "tx_descr_sector_fr"}
    ]
    description_counts = {
        str(column): {
            str(value): int(count)
            for value, count in unmatched_rows[column].value_counts(dropna=False).items()
        }
        for column in description_columns
    }
    validity_counts = {}
    for column in ("DT_STRT_SECTOR", "DT_STOP_SECTOR"):
        if column in unmatched_rows.columns:
            validity_counts[column] = {
                str(value): int(count)
                for value, count in unmatched_rows[column].value_counts(dropna=False).items()
            }

    population_total_column = "TOTAL" if "TOTAL" in population.columns else None
    population_totals: dict[str, Any] = {
        "column": population_total_column,
        "basis_note": (
            "TOTAL is the 2025 source-table field. The official linked 2020 variable sheet defines "
            "the analogous POPULATION field as number of individuals, but does not define TOTAL."
        ),
    }
    if population_total_column:
        numeric_total = pd.to_numeric(population[population_total_column], errors="coerce")
        matched_total = pd.to_numeric(
            population.loc[~unmatched_mask, population_total_column], errors="coerce"
        )
        unmatched_total = pd.to_numeric(
            population.loc[unmatched_mask, population_total_column], errors="coerce"
        )
        population_totals.update({
            "unparseable_rows": int(numeric_total.isna().sum()),
            "total_before_join": int(numeric_total.sum()) if numeric_total.notna().all() else None,
            "total_after_join": int(matched_total.sum()) if matched_total.notna().all() else None,
            "unmatched_total": int(unmatched_total.sum()) if unmatched_total.notna().all() else None,
        })

    likely_reason = None
    if (
        len(unmatched_codes) > 0
        and all(re.fullmatch(r"\d{5}ZZZZ", code) for code in unmatched_codes)
        and any("localisable" in str(value).lower() or "lokalis" in str(value).lower()
                for column in description_columns for value in unmatched_rows[column].unique())
    ):
        likely_reason = (
            "All unmatched codes use the ZZZZ suffix and their official Dutch/French descriptions say "
            "they are not localisable in a statistical sector. These are likely non-geocodable population "
            "records without a sector polygon, rather than expired or malformed sector codes. They remain "
            "in the source population table and are summarized separately, not dropped."
        )

    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    unmatched_rows.to_csv(NON_GEOCODABLE_PATH, index=False, encoding="utf-8")
    return {
        "status": "matched",
        **selected,
        "unmatched_population_code_count": len(unmatched_codes),
        "unmatched_population_code_patterns": dict(sorted(code_patterns.items())),
        "unmatched_population_code_examples": unmatched_codes[:10],
        "unmatched_population_descriptions": description_counts,
        "unmatched_population_validity_dates": validity_counts,
        "population_totals": population_totals,
        "non_geocodable_population_records": {
            "row_count": int(len(unmatched_rows)),
            "total": population_totals.get("unmatched_total"),
            "file": str(NON_GEOCODABLE_PATH.relative_to(ROOT)),
            "spatial_analysis": "excluded: no corresponding statistical-sector geometry",
        },
        "likely_reason": likely_reason,
    }


def extract_geojson(archive_path: Path, destination: Path) -> Path:
    with zipfile.ZipFile(archive_path) as archive:
        candidates = [
            name for name in archive.namelist()
            if name.lower().endswith((".geojson", ".json"))
        ]
        if len(candidates) != 1:
            raise ValueError(f"Expected one GeoJSON member; found {candidates}")
        member = candidates[0]
        output = destination / Path(member).name
        with archive.open(member) as source, output.open("wb") as target:
            while True:
                chunk = source.read(1024 * 1024)
                if not chunk:
                    break
                target.write(chunk)
    return output


def polygonal_parts(geometry: Any) -> list[Polygon]:
    if isinstance(geometry, Polygon):
        return [geometry]
    if isinstance(geometry, (MultiPolygon, GeometryCollection)):
        return [part for component in geometry.geoms for part in polygonal_parts(component)]
    return []


def non_polygon_component_count(geometry: Any) -> int:
    if isinstance(geometry, Polygon):
        return 0
    if hasattr(geometry, "geoms"):
        return sum(non_polygon_component_count(component) for component in geometry.geoms)
    return 1


def inspect_sectors(path: Path) -> tuple[gpd.GeoDataFrame, dict[str, Any]]:
    with tempfile.TemporaryDirectory() as temporary:
        geojson_path = extract_geojson(path, Path(temporary))
        sectors = gpd.read_file(geojson_path)
    source_crs = str(sectors.crs) if sectors.crs else None
    crs_assignment = None
    if sectors.crs is None:
        sectors = sectors.set_crs(TARGET_CRS)
        source_crs = "Not embedded; assigned EPSG:31370 based on the official Statbel source page."
        crs_assignment = "EPSG:31370 per official source page"
    transformed = sectors.to_crs(TARGET_CRS)
    geometry = transformed.geometry
    summary = table_summary(pd.DataFrame(sectors.drop(columns=sectors.geometry.name)))
    summary.update({
        "source_crs": source_crs,
        "target_crs": TARGET_CRS,
        "crs_assignment": crs_assignment,
        "missing_geometries": int(geometry.isna().sum()),
        "invalid_geometries": int((~geometry.is_valid & geometry.notna()).sum()),
        "valid_geometries": int((geometry.is_valid & geometry.notna()).sum()),
    })
    code_column = None
    if "cd_sector" in {str(column).lower() for column in transformed.columns}:
        code_column = next(column for column in transformed.columns if str(column).lower() == "cd_sector")
        invalid_mask = ~geometry.is_valid & geometry.notna()
        summary["invalid_geometry_sector_codes"] = [
            str(value) for value in transformed.loc[invalid_mask, code_column].tolist()
        ]

    repaired = transformed.copy()
    repair_records = []
    for index in transformed.index[~geometry.is_valid & geometry.notna()]:
        source_geometry = transformed.at[index, transformed.geometry.name]
        repaired_geometry = shapely.make_valid(source_geometry)
        parts = polygonal_parts(repaired_geometry)
        if not parts:
            raise ValueError(f"Geometry repair produced no polygonal parts for row {index}.")
        output_geometry = parts[0] if len(parts) == 1 else shapely.union_all(parts)
        if output_geometry.geom_type not in {"Polygon", "MultiPolygon"} or not output_geometry.is_valid:
            raise ValueError(f"Geometry repair did not produce a valid polygon for row {index}.")
        repaired.at[index, repaired.geometry.name] = output_geometry
        code = str(transformed.at[index, code_column]) if code_column else str(index)
        repair_records.append({
            "sector_code": code,
            "source_geometry_type": source_geometry.geom_type,
            "repaired_geometry_type": output_geometry.geom_type,
            "source_area_m2": float(source_geometry.area),
            "repaired_area_m2": float(output_geometry.area),
            "area_change_m2": float(output_geometry.area - source_geometry.area),
            "discarded_non_polygon_components": non_polygon_component_count(repaired_geometry),
        })

    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    output = PROCESSED_DIR / "statbel_sectors_2025_epsg31370.gpkg"
    transformed.to_file(output, layer="sectors", driver="GPKG")
    summary["prepared_file"] = str(output.relative_to(ROOT))
    repaired_output = PROCESSED_DIR / "statbel_sectors_2025_epsg31370_repaired.gpkg"
    repaired.to_file(repaired_output, layer="sectors", driver="GPKG")
    summary["geometry_repair"] = {
        "method": "shapely.make_valid; retain Polygon/MultiPolygon parts only",
        "repaired_feature_count": len(repair_records),
        "invalid_geometries_after_repair": int((~repaired.geometry.is_valid & repaired.geometry.notna()).sum()),
        "valid_geometries_after_repair": int((repaired.geometry.is_valid & repaired.geometry.notna()).sum()),
        "area_calculation_crs": TARGET_CRS,
        "repaired_file": str(repaired_output.relative_to(ROOT)),
        "area_changes": repair_records,
    }
    return transformed, summary


def inspect_gtfs_table(archive: zipfile.ZipFile, member: str, duplicate_check: bool = False) -> dict[str, Any]:
    with archive.open(member) as binary:
        text = io.TextIOWrapper(binary, encoding="utf-8-sig", newline="")
        reader = csv.reader(text)
        try:
            columns = next(reader)
        except StopIteration:
            return {
                "rows": 0,
                "columns": [],
                "missing_values_by_column": {},
                "duplicate_full_rows": 0 if duplicate_check else None,
                "duplicate_check_performed": duplicate_check,
            }
        missing = [0] * len(columns)
        rows = 0
        malformed_rows = 0
        seen_rows: set[tuple[str, ...]] = set()
        duplicate_rows = 0
        for row in reader:
            rows += 1
            if len(row) != len(columns):
                malformed_rows += 1
            for index in range(len(columns)):
                if index >= len(row) or not row[index].strip():
                    missing[index] += 1
            if duplicate_check:
                record = tuple(row)
                if record in seen_rows:
                    duplicate_rows += 1
                else:
                    seen_rows.add(record)
    return {
        "rows": rows,
        "columns": columns,
        "missing_values_by_column": dict(zip(columns, missing)),
        "malformed_row_width_count": malformed_rows,
        "duplicate_full_rows": duplicate_rows if duplicate_check else None,
        "duplicate_check_performed": duplicate_check,
    }


def inspect_gtfs_stops(archive: zipfile.ZipFile, operator: str) -> tuple[gpd.GeoDataFrame, dict[str, Any]]:
    with archive.open("stops.txt") as binary:
        stops = pd.read_csv(binary, dtype=str, keep_default_na=False)
    required = {"stop_id", "stop_lat", "stop_lon"}
    missing_columns = sorted(required - set(stops.columns))
    if missing_columns:
        raise ValueError(f"{operator} stops.txt is missing required columns: {missing_columns}")

    latitude = pd.to_numeric(stops["stop_lat"], errors="coerce")
    longitude = pd.to_numeric(stops["stop_lon"], errors="coerce")
    valid_coords = latitude.between(-90, 90) & longitude.between(-180, 180)
    missing_coords = stops["stop_lat"].eq("") | stops["stop_lon"].eq("")
    usable = valid_coords & ~missing_coords
    points = gpd.GeoDataFrame(
        stops.loc[usable].copy(),
        geometry=gpd.points_from_xy(longitude.loc[usable], latitude.loc[usable]),
        crs="EPSG:4326",
    ).to_crs(TARGET_CRS)
    duplicate_ids = int(stops["stop_id"].duplicated(keep=False).sum())
    duplicate_rows = int(stops.duplicated().sum())
    result = {
        "rows": int(len(stops)),
        "columns": [str(column) for column in stops.columns],
        "missing_values_by_column": missing_by_column(stops),
        "duplicate_full_rows": duplicate_rows,
        "rows_with_duplicate_stop_id": duplicate_ids,
        "missing_or_invalid_coordinate_rows": int((~usable).sum()),
        "coordinate_source_crs": "EPSG:4326 (GTFS latitude/longitude convention)",
        "target_crs": TARGET_CRS,
        "usable_point_count": int(len(points)),
        "valid_geometries": int(points.geometry.is_valid.sum()),
        "invalid_geometries": int((~points.geometry.is_valid).sum()),
    }
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    output = PROCESSED_DIR / f"gtfs_stops_{operator}_epsg31370.gpkg"
    points.to_file(output, layer="stops", driver="GPKG")
    result["prepared_file"] = str(output.relative_to(ROOT))
    return points, result


def inspect_gtfs(path: Path, operator: str) -> dict[str, Any]:
    tables: dict[str, Any] = {}
    feed_info = None
    with zipfile.ZipFile(path) as archive:
        members = {Path(name).name.lower(): name for name in archive.namelist() if name.lower().endswith(".txt")}
        if "stops.txt" not in members:
            raise ValueError(f"{path.name} does not contain required GTFS stops.txt")
        for basename, member in sorted(members.items()):
            tables[basename] = inspect_gtfs_table(
                archive,
                member,
                duplicate_check=basename == "stops.txt",
            )
        if "feed_info.txt" in members:
            with archive.open(members["feed_info.txt"]) as binary:
                info_frame = pd.read_csv(binary, dtype=str, keep_default_na=False)
            reported_fields = (
                "feed_publisher_name",
                "feed_start_date",
                "feed_end_date",
                "feed_version",
                "feed_lang",
                "default_lang",
            )
            feed_info = [
                {field: str(row[field]).strip() for field in reported_fields if field in info_frame.columns}
                for _, row in info_frame.iterrows()
            ]
        _, stops_report = inspect_gtfs_stops(archive, operator)
    return {
        "tables": tables,
        "feed_info": feed_info,
        "duplicate_check_scope": "Exact full-row duplicates are checked for stops.txt; stop_id duplicates are checked separately.",
        "stops": stops_report,
    }


def write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accept-gtfs-terms", action="store_true", help=f"Confirm catalog terms before downloading GTFS feeds ({GTFS_TERMS_URL}).")
    parser.add_argument("--validate-only", action="store_true", help="Validate existing local archives without network requests.")
    parser.add_argument("--force", action="store_true", help="Replace valid existing archives with fresh source downloads.")
    parser.add_argument("--allow-incomplete", action="store_true", help="Write a partial report and exit successfully when sources are unavailable.")
    args = parser.parse_args()
    if not args.validate_only and not args.accept_gtfs_terms:
        parser.error("Review the Belgian Mobility terms and pass --accept-gtfs-terms before downloading static GTFS.")

    manifest: dict[str, Any] = {
        "manifest_created_at_utc": now_utc(),
        "gtfs_terms_url": GTFS_TERMS_URL,
        "gtfs_terms_confirmation_flag_used": bool(args.accept_gtfs_terms),
        "cross_checks": [{
            "source_url": POPULATION_CROSS_CHECK_URL,
            "published_date": "2025-06-11",
            "reference_date": "2025-01-01",
            "reported_legal_inhabitants": POPULATION_CROSS_CHECK_TOTAL,
            "compared_field": "Statbel population table TOTAL sum",
        }],
        "sources": {},
    }
    for source_id, source in SOURCES.items():
        path = RAW_DIR / source["filename"]
        record: dict[str, Any] = {
            "source_id": source_id,
            "source_page_url": source["page_url"],
            "download_url": source["download_url"],
            "local_file": str(path.relative_to(ROOT)),
            "license": source["license"],
            "attribution": source["attribution"],
        }
        try:
            if not args.validate_only and (args.force or not path.exists()):
                record.update(download_archive(source_id, args.force))
            elif path.exists() and zipfile.is_zipfile(path):
                record.update(file_record(source_id, path))
            elif path.exists():
                raise RuntimeError(f"{path} exists but is not a valid ZIP archive.")
            else:
                record["status"] = "missing"
        except (RuntimeError, ValueError, OSError, zipfile.BadZipFile, UnicodeError) as exc:
            record["status"] = "download_or_archive_error"
            record["error"] = str(exc)
        manifest["sources"][source_id] = record

    report: dict[str, Any] = {
        "generated_at_utc": now_utc(),
        "status": "incomplete",
        "accessibility_analysis_started": False,
        "target_crs": TARGET_CRS,
        "population": None,
        "sectors": None,
        "sector_code_join": None,
        "gtfs": {},
        "incomplete_sources": [],
    }

    population_id = "statbel_population_2025_new"
    population_path = RAW_DIR / SOURCES[population_id]["filename"]
    population_frame = None
    if population_path.exists() and zipfile.is_zipfile(population_path):
        try:
            population_frame, table_metadata = read_population_table(population_path)
            report["population"] = {**table_summary(population_frame), **table_metadata}
            total_column = "TOTAL" if "TOTAL" in population_frame.columns else None
            numeric_total = (
                pd.to_numeric(population_frame[total_column], errors="coerce")
                if total_column else pd.Series(dtype="float64")
            )
            table_total = (
                int(numeric_total.sum())
                if total_column and numeric_total.notna().all()
                else None
            )
            report["population"]["official_national_total_cross_check"] = {
                "source_url": POPULATION_CROSS_CHECK_URL,
                "published_date": "2025-06-11",
                "reference_date": "2025-01-01",
                "reported_legal_inhabitants": POPULATION_CROSS_CHECK_TOTAL,
                "table_field": total_column,
                "table_total": table_total,
                "difference": (
                    table_total - POPULATION_CROSS_CHECK_TOTAL
                    if table_total is not None else None
                ),
                "matches": (
                    table_total == POPULATION_CROSS_CHECK_TOTAL
                    if table_total is not None else None
                ),
            }
        except (RuntimeError, ValueError, OSError, zipfile.BadZipFile, UnicodeError) as exc:
            report["population"] = {"error": str(exc)}
            report["incomplete_sources"].append(population_id)
    else:
        report["incomplete_sources"].append(population_id)

    sectors_id = "statbel_sectors_2025_epsg31370"
    sectors_path = RAW_DIR / SOURCES[sectors_id]["filename"]
    sectors_frame = None
    if sectors_path.exists() and zipfile.is_zipfile(sectors_path):
        try:
            sectors_frame, report["sectors"] = inspect_sectors(sectors_path)
        except (RuntimeError, ValueError, OSError, zipfile.BadZipFile, UnicodeError) as exc:
            report["sectors"] = {"error": str(exc)}
            report["incomplete_sources"].append(sectors_id)
    else:
        report["incomplete_sources"].append(sectors_id)

    if population_frame is not None and sectors_frame is not None:
        report["sector_code_join"] = sector_join_report(population_frame, sectors_frame)
    else:
        report["sector_code_join"] = {"status": "not_computed", "reason": "Both valid Statbel tables are required."}

    for source_id, operator in (
        ("gtfs_delijn", "delijn"),
        ("gtfs_stibmivb", "stibmivb"),
        ("gtfs_tec", "tec"),
        ("gtfs_nmbssncb", "nmbssncb"),
    ):
        path = RAW_DIR / SOURCES[source_id]["filename"]
        if not path.exists() or not zipfile.is_zipfile(path):
            report["incomplete_sources"].append(source_id)
            continue
        try:
            report["gtfs"][operator] = inspect_gtfs(path, operator)
        except (RuntimeError, ValueError, OSError, zipfile.BadZipFile, UnicodeError) as exc:
            report["gtfs"][operator] = {"error": str(exc)}
            report["incomplete_sources"].append(source_id)

    if report["incomplete_sources"]:
        report["status"] = "incomplete"
    elif (
        report["sector_code_join"]["status"] != "matched"
        or (
            report["population"]
            and report["population"].get("official_national_total_cross_check", {}).get("matches") is not True
        )
        or (
            report["sectors"]
            and report["sectors"].get("geometry_repair", {}).get("invalid_geometries_after_repair", 0) > 0
        )
        or any(
            feed.get("error")
            or feed.get("stops", {}).get("invalid_geometries", 0) > 0
            or feed.get("stops", {}).get("missing_or_invalid_coordinate_rows", 0) > 0
            for feed in report["gtfs"].values()
        )
    ):
        report["status"] = "review_required"
    else:
        report["status"] = "complete"
    write_json(MANIFEST_PATH, manifest)
    write_json(REPORT_PATH, report)
    print(f"Manifest: {MANIFEST_PATH.relative_to(ROOT)}")
    print(f"Validation report: {REPORT_PATH.relative_to(ROOT)}")
    print(f"Incomplete sources: {', '.join(report['incomplete_sources']) or 'none'}")
    if report["sector_code_join"]["status"] != "matched":
        print(f"Sector-code join: {report['sector_code_join']['status']}")
    if report["incomplete_sources"] and not args.allow_incomplete:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
