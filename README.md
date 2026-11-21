# HeatLens

**Explore historical urban climate patterns across cities worldwide.**

HeatLens is an open-data geospatial analytics application. Search for a city, load its historical climate grid, explore temperature patterns on an interactive map, compare long-term trends, run a baseline model, screen temperature thresholds, and export the selected city's data for further analysis.

## What you can do

- **Search globally:** find cities and populated places by name and country.
- **Explore climate grids:** load a consistent study grid around the selected location and map the returned ERA5-Land cells.
- **Compare climate patterns:** review daily temperature and humidity summaries and monthly trends.
- **Inspect model results:** compare next-day maximum-temperature models against a persistence baseline using chronological holdout evaluation.
- **Screen threshold days:** rank grid cells by the number of days above an analyst-selected temperature threshold.
- **Add geographic context:** optionally retrieve mapped localities, parks, hospitals and clinics from OpenStreetMap.
- **Export analysis data:** download daily climate records as CSV and grid summaries as GeoJSON for use in Power BI or GIS tools.

HeatLens starts without a preloaded or synthetic dataset. A user selects a location and explicitly loads the public data used for that analysis.

## Data sources and methodology

### Historical climate data

HeatLens retrieves daily data from the Open-Meteo Historical Weather API using the **ERA5-Land** reanalysis model. The variables currently used are:

- Daily mean, maximum and minimum 2 m air temperature.
- Daily mean 2 m relative humidity.

ERA5-Land is a global reanalysis dataset with a nominal 0.1° grid (approximately 11 km north–south; east–west distance varies with latitude). The grid is generated around the coordinates of the selected location. The coordinates returned by the data provider are retained for mapping and export.

The default analysis period is 1 January 2023 through 31 December 2025. The API accepts a maximum period of approximately three years per request to keep data retrieval manageable.

**Interpretation:** ERA5-Land contains gridded, model-based near-surface air-weather estimates. These values are not satellite land-surface temperature (LST), direct weather-station observations, or street-level/neighbourhood measurements. The selected grid is a study area around a place, not an official municipal boundary.

### Global place search

The city search uses the Open-Meteo Geocoding API to return place names, administrative areas, countries, coordinates and time zones. The selected coordinates are passed to the climate ingestion endpoint; the application does not rely on a single hard-coded study location.

### Geographic context

Optional geographic context is queried from OpenStreetMap using the Overpass API. The current query includes mapped localities, parks and healthcare features. OSM coverage and tagging vary between places; missing features do not prove that a facility or place does not exist. These features provide map context and are not climate observations.

### Baseline model

The model workflow estimates the next day's ERA5-Land daily maximum 2 m air temperature from recent temperature, humidity and seasonal features. Linear Regression and Random Forest are compared using a chronological train/test split. A persistence baseline (tomorrow equals today's maximum) is reported alongside model metrics.

The model evaluates the reanalysis series itself. Its scores should not be represented as verified station-level forecast accuracy or as a citywide operational forecast.

## Project structure

```text
HeatLens/
├── backend/
│   ├── main.py
│   ├── handler.py
│   ├── requirements.txt
│   └── tests/
├── frontend/
│   ├── src/
│   │   ├── App.jsx
│   │   ├── main.jsx
│   │   └── styles.css
│   ├── package.json
│   └── .env.example
├── .github/workflows/ci.yml
├── Dockerfile
├── amplify.yml
└── README.md
```

## Run locally

### Prerequisites

- Python 3.12.
- Node.js 22.12 or later and npm.

### 1. Start the backend

From the project root:

```bash
cd backend
python -m venv .venv
```

Activate the environment:

```bash
# macOS / Linux
source .venv/bin/activate

# Windows PowerShell
.venv\Scripts\Activate.ps1
```

Install dependencies and start the API:

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port 8000
```

The API documentation is available at `http://localhost:8000/docs`.

### 2. Start the frontend

In a second terminal, from the project root:

```bash
cd frontend
npm install
```

Copy `.env.example` to `.env` if you need to configure a non-default API address. The default API address is `http://localhost:8000`.

Start the development server:

```bash
npm run dev
```

Open `http://localhost:5173` in your browser. Search for a city, select the correct country/region result, and HeatLens will load the historical climate grid for that location.

## API reference

Interactive API documentation is available at `/docs` when the backend is running.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/health` | API health and data-load status |
| GET | `/api/metadata` | Selected location, period, data source and grid details |
| GET | `/api/locations/search?name=...` | Search worldwide cities and populated places |
| POST | `/api/ingest/location` | Load ERA5-Land data for selected coordinates |
| POST | `/api/ingest/osm` | Load OpenStreetMap context for the current study area |
| GET | `/api/osm/features` | Return the currently loaded OSM features |
| GET | `/api/summary` | Summary metrics for the selected climate dataset |
| GET | `/api/grid-cells` | Per-cell climate summaries |
| GET | `/api/trends` | Monthly temperature and humidity trends |
| GET | `/api/model/metrics` | Model evaluation metrics and feature importance |
| GET | `/api/planning/heat-screen` | Grid-cell temperature-threshold screening |
| GET | `/api/export/powerbi.csv` | Daily climate records as CSV |
| GET | `/api/export/geojson` | Grid-cell summaries as GeoJSON |

## Power BI

1. Start the backend and load the city you want to analyse.
2. In Power BI Desktop, select **Get data → Web** and enter the CSV export URL, or download the CSV from **Data & exports** and import it with **Text/CSV**.
3. Set `date` to the Date data type and temperature/humidity fields to Decimal Number.
4. Use `grid_id` to distinguish the ERA5-Land cells and `date` for time-based analysis.

Suggested DAX measures (assuming the imported table is named `heatlens_era5_land_daily`):

```dax
Grid Cell Count = DISTINCTCOUNT(heatlens_era5_land_daily[grid_id])

Daily Record Count = COUNTROWS(heatlens_era5_land_daily)

Mean 2m Air Temperature = AVERAGE(heatlens_era5_land_daily[temperature_2m_mean])

Mean Daily Maximum Temperature = AVERAGE(heatlens_era5_land_daily[temperature_2m_max])

Highest Daily Maximum Temperature = MAX(heatlens_era5_land_daily[temperature_2m_max])

Mean Relative Humidity = AVERAGE(heatlens_era5_land_daily[relative_humidity_2m_mean])

Grid Cell-Days at or above 40C =
COUNTROWS(
    FILTER(
        heatlens_era5_land_daily,
        heatlens_era5_land_daily[temperature_2m_max] >= 40
    )
)
```

## Testing

Backend unit tests:

```bash
cd backend
python -m pip install pytest
pytest -q
```

Frontend production build:

```bash
cd frontend
npm install
npm run build
```

The unit tests use small controlled fixtures to verify parsing, analytics and location-grid generation. They do not insert demo records into the running application. Live data requests require outbound network access and are not part of the offline unit test suite.

## Deployment

The backend and frontend can be deployed as separate services. Configure the backend's `CORS_ORIGINS` environment variable with the exact public frontend origin, and set `VITE_API_BASE_URL` to the public backend URL when building the frontend. The root Dockerfile packages the backend API; the frontend Dockerfile can be built and hosted separately.

Do not expose the API publicly without adding appropriate authentication, rate limiting, monitoring and operational controls. The included application is an analytical prototype, not a public-health alerting service.

## Data storage and service requirements

- Climate and OSM records are held in backend process memory. They are not persisted to disk or a database; restarting the backend requires the selected location's data to be loaded again.
- No synthetic values are substituted when an external data request fails.
- Open-Meteo and Overpass are external public data services. Their availability, request limits and terms may change.
- Open-Meteo's public API terms should be checked before commercial use. The source datasets require attribution.

## Attribution

- Climate data: [Open-Meteo Historical Weather API](https://open-meteo.com/en/docs/historical-weather-api), [Open-Meteo Geocoding API](https://open-meteo.com/en/docs/geocoding-api), and ERA5-Land. Attribute the data as required by the provider's current terms.
- Geographic features: [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright), Open Database License (ODbL).
- Basemap: OpenFreeMap / OpenMapTiles / OpenStreetMap contributors. Retain visible attribution in the application.
- Map context query service: [Overpass API](https://wiki.openstreetmap.org/wiki/Overpass_API).

## Future data extensions

Satellite-derived land-surface temperature, land-cover fractions, population exposure and ground-station observations are not part of the current pipeline. They should only be added through separate, documented data pipelines with their own dates, spatial resolution, quality controls and licensing.
