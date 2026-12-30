# Belgium Public Transport Accessibility Dashboard

An interactive, Belgium-wide dashboard portfolio project exploring how public transport access relates to where people live.

## Objective

Identify areas where public transport accessibility is low relative to the population, and compare estimated stop coverage across Belgium's regions.

## Data

- **Population:** Statbel 2025 population data.
- **Geography:** Statbel statistical sector boundaries.
- **Public transport:** GTFS feeds from SNCB/NMBS, STIB/MIVB, De Lijn, and LETEC.

The analysis will document the data versions, download dates, coordinate reference systems, and any provider-specific processing decisions to support reproducibility.

## Method

1. Preprocess the statistical sector boundaries and provider GTFS data in GIS-aware workflows. Normalize coordinate reference systems and extract stop locations from the feeds.
2. Calculate population density for each statistical sector from its population and area.
3. Create straight-line 500 m and 1 km buffers around public transport stops. Combine overlapping buffer areas before measuring sector coverage, so overlaps are not counted multiple times.
4. Intersect the buffered coverage areas with statistical sectors and summarize estimated population coverage at sector level. Compare the resulting measures across regions.

Population coverage is an estimate, not a measure of actual door-to-door access. Applying the covered area share of a sector to its population assumes that residents are distributed uniformly within that sector; small or unevenly populated sectors can therefore produce misleading estimates. Straight-line buffers do not account for walking routes, street networks, barriers, or station entrances. Stop proximity also does not describe service frequency, operating hours, capacity, reliability, affordability, or accessibility for people with mobility needs. Results depend on the date and completeness of the population and GTFS data, and should be interpreted as a comparative screening measure.

## Technology

- Python
- Pandas
- GeoPandas
- Streamlit

## Deliverables

- Interactive nationwide map of estimated stop coverage.
- Regional comparison of accessibility measures.
- Reproducible analysis code.
- English project and methodology documentation.

## Project status

All six requested archives are locally available and validation is complete. The population table total (11,825,551) matches Statbel's official national population cross-check for 1 January 2025. All 20,781 boundary sectors match population sector codes; 402 additional population records (7,654 in `TOTAL`) are described by Statbel as not localisable in a sector. They are retained separately and excluded from spatial analysis because they have no corresponding boundary. Four invalid boundary geometries were repaired in a separate analysis-ready GeoPackage; the original geometries remain in the unrepaired layer. Accessibility analysis and dashboard implementation have not started.

## Data ingestion

Install the Python dependencies with `pip install -r requirements.txt`, then run:

```shell
python scripts/ingest_data.py --accept-gtfs-terms
```

The GTFS flag confirms that the operator feeds' catalog terms have been reviewed. The script stores source archives under `data/raw/` (ignored by Git), writes a source manifest and validation report under `data/`, and saves original and repaired sector layers plus projected stop geometries in `data/processed/`. To validate already downloaded files without making network requests, use `--validate-only`. See [data/README.md](data/README.md) for source provenance and license notes.
