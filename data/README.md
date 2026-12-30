# Data collection and preprocessing

Run `python scripts/ingest_data.py --accept-gtfs-terms` after reviewing the Belgian Mobility catalog terms. To inspect files already saved locally without contacting any source, run `python scripts/ingest_data.py --validate-only`.

The script saves original ZIP archives in `data/raw/`; that directory is excluded from Git. It writes `data/source_manifest.json` with the source URLs, retrieval metadata, checksums, and license notes, and `data/validation_report.json` with observed schema and data-quality checks. Prepared GeoPackage files are written to `data/processed/`.

## Sources and terms

| Dataset | Official source page | Download endpoint | License / attribution |
|---|---|---|---|
| Statbel 2025 population, new sector breakdown | https://statbel.fgov.be/en/open-data/population-statistical-sector-12 | https://statbel.fgov.be/sites/default/files/files/opendata/bevolking/sectoren/OPENDATA_SECTOREN_2025_NEW.zip | Statbel Open Data License. The population ZIP has no separate license document; the boundary ZIP includes Statbel license documents requiring source/producer and last-update attribution. Confirm applicability to the population file before redistribution. |
| Statbel 2025 statistical sector boundaries, Belgian Lambert 1972 | https://statbel.fgov.be/en/open-data/statistical-sectors-2025 | https://statbel.fgov.be/sites/default/files/files/opendata/Statistische%20sectoren/sh_statbel_statistical_sectors_31370_20250101.geojson.zip | Statbel Open Data License included in the archive; requires attribution to the source/producer and last-update date. Its French and Dutch documents cite different CC BY compatibility versions, so it is recorded as the Statbel Open Data License, not as a specific CC BY version. |
| De Lijn static GTFS | https://data.belgianmobility.io/en/data.html | https://api-management-discovery-production.azure-api.net/api/gtfs/feed/delijn/static | CC BY 4.0; attribute Belgian Mobility Open Data and the feed's update date. |
| STIB-MIVB static GTFS | https://data.belgianmobility.io/en/data.html | https://api-management-discovery-production.azure-api.net/api/gtfs/feed/stibmivb/static | CC BY 4.0; attribute Belgian Mobility Open Data and the feed's update date. |
| LETEC static GTFS | https://data.belgianmobility.io/en/data.html | https://api-management-discovery-production.azure-api.net/api/gtfs/feed/tec/static | CC BY 4.0; attribute Belgian Mobility Open Data and the feed's update date. |
| SNCB/NMBS static GTFS | https://data.belgianmobility.io/en/data.html | https://api-management-discovery-production.azure-api.net/api/gtfs/feed/nmbssncb/static | CC BY 4.0; attribute Belgian Mobility Open Data and the feed's update date. |

Belgian Mobility catalog terms: https://data.belgianmobility.io/en/terms.html. The catalog requires consent before downloading, limits anonymous access to 100 requests per day and 10 per minute, and provides data as-is without warranties. The script never retries a failed request or switches to an alternate source.

## Validation and scope

The ingestion report records source columns, row counts, missing values, duplicate population/boundary rows, duplicate stop rows and IDs, GTFS table inventory, stop coordinate checks, source and target CRS, geometry validity, and population-to-boundary sector-code match rates when both Statbel files are available. For GTFS tables other than `stops.txt`, the report records row counts and missing values but does not calculate duplicate-row counts. GTFS stop coordinates follow the GTFS latitude/longitude convention (EPSG:4326); the script reprojects stop and sector geometries to EPSG:31370 for subsequent metric work. It retains the unrepaired sector layer and writes repaired geometries to a separate `statbel_sectors_2025_epsg31370_repaired.gpkg`.

This step does not create stop buffers, calculate accessibility, or estimate covered population. A partial validation report explicitly lists unavailable or unreadable sources; it must not be treated as evidence that the full dataset has passed validation.

## Current collection status (2026-12-30)

The four official static GTFS archives were retrieved through the catalog after its terms were accepted; the two Statbel archives were supplied manually. All six pass ZIP integrity checks. Retrieval/file timestamps, source URLs, licenses, and SHA-256 checksums are recorded in `data/source_manifest.json`.

The population TXT member has 21,183 rows and 10 columns, with no missing values or duplicate rows. The boundary GeoJSON has 20,781 features in EPSG:31370, no missing geometries, no duplicate rows, and four invalid geometries in the source layer (`25122F29K`, `63067D69K`, `92141F09K`, `93056N09K`). The `tx_munty_dstr` field is missing in 20,468 features; `cd_prov_refnis` and its province-name fields are missing in 749 features each.

The corrected join uses population `CD_SECTOR` and boundary `cd_sector`: 20,781 of 20,781 boundary codes match (100%); 20,781 of 21,183 unique population codes match (98.10%). The other 402 codes all match `NNNNNZZZZ` (five digits followed by `ZZZZ`); their Dutch/French descriptions are “Niet te lokaliseren in een sector” / “Non localisable dans un secteur,” and all have start date `31/12/1981` and end date `31/12/9999`. Statbel’s descriptions and validity fields indicate these are intentionally non-localisable population records, not ordinary sector polygons. They are retained in the population source and summarized separately, not silently excluded.

The source `TOTAL` column sums to **11,825,551**, matching Statbel’s official report, [“On 01 January 2025, Belgium had 11,825,551 inhabitants”](https://statbel.fgov.be/en/news/01-january-2025-belgium-had-11825551-inhabitants-0) (published 11 June 2025). The cross-check is against the reported national count of legal inhabitants on 1 January 2025. Matched rows sum to **11,817,897**; the 402 unmatched records sum to **7,654**. The ingestion script writes those records, preserving their source columns, to the local `data/processed/population_2025_non_geocodable.csv`. They are kept separately and excluded from spatial analysis because they have no corresponding statistical-sector geometry; their count is reported rather than allocated to sectors.

The linked Statbel variable workbook documents an analogous 2020 `POPULATION` field as a count of individuals but does not define the 2025 `TOTAL` field name. The exact match to the official 2025 national total is recorded as a cross-check; the field’s unit interpretation is otherwise reported as supplied.

The four invalid source geometries were repaired with Shapely `make_valid`; only polygonal parts were retained. All four outputs are valid Polygons, with no non-polygon parts discarded. The repaired layer contains 20,781 valid features in EPSG:31370. Area changes are negligible at floating-point precision:

| Sector code | Source area (m²) | Repaired area (m²) | Change (m²) |
|---|---:|---:|---:|
| `25122F29K` | 3,085,005.681209898 | 3,085,005.681209898 | 0 |
| `63067D69K` | 6,262,704.500202085 | 6,262,704.500202096 | 0.0000000112 |
| `92141F09K` | 4,097,633.527086623 | 4,097,633.527086624 | 0.0000000009 |
| `93056N09K` | 9,148,533.615004100 | 9,148,533.615004104 | 0.0000000037 |

The boundary archive’s included Statbel Open Data License document confirms free, worldwide, non-exclusive reuse (including commercial use), subject to attribution of the source/producer and last-update date, and disclaims warranties. The archive’s Dutch and French license PDFs cite different CC BY compatibility versions; this documentation therefore identifies the license as the Statbel Open Data License, not as one specific CC BY version. The population ZIP contains no separate license document. The boundary archive’s license is verified from its documents, but its applicability to the separate population ZIP is not independently confirmed.

GTFS stop counts are De Lijn 52,385; STIB-MIVB 2,745; LETEC 46,531; and SNCB/NMBS 2,832. No stop rows or IDs are duplicated, all stop coordinates are present and in range, and all 104,493 stop geometries are valid after projection from the GTFS EPSG:4326 convention to EPSG:31370. Feed-table columns, row counts, and missing values are detailed in `data/validation_report.json`.

The latest report status is `complete`: all six archives were readable, the 2025 population sum matches the official cross-check, the source geometry repairs produced valid output, and all GTFS stops have valid coordinates/geometries. The 402 non-localisable population records (7,654 in `TOTAL`) remain preserved separately and are excluded from spatial analysis, not deleted. No accessibility analysis has been performed.
