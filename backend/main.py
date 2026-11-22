"""HeatLens API — real public-data edition.

No synthetic observations are loaded. The user explicitly triggers data ingestion
from Open-Meteo ERA5-Land historical reanalysis and OpenStreetMap Overpass.
Climate variables are near-surface air-weather reanalysis, NOT satellite land
surface temperature (LST) and NOT direct station observations.
All ingested data is held in process memory only; no dataset is written to disk.
"""
from __future__ import annotations

import asyncio
import io
import json
import math
import os
import time
from datetime import date
from typing import Any

import httpx
import numpy as np
import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from sklearn.ensemble import RandomForestRegressor
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

OPEN_METEO_URL = "https://archive-api.open-meteo.com/v1/archive"
GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
OPEN_METEO_DOCS = "https://open-meteo.com/en/docs/historical-weather-api"
OVERPASS_DOCS = "https://wiki.openstreetmap.org/wiki/Overpass_API"
OSM_ATTRIBUTION = "© OpenStreetMap contributors"
OPEN_METEO_ATTRIBUTION = "Weather data: Open-Meteo / ERA5-Land; CC BY 4.0"

DAILY_VARIABLES = [
    "temperature_2m_mean",
    "temperature_2m_max",
    "temperature_2m_min",
    "relative_humidity_2m_mean",
]

DATA = pd.DataFrame()
OSM_FEATURES: list[dict[str, Any]] = []
DATA_METADATA: dict[str, Any] = {}

# Geocoding cache reduces repeated upstream requests while a user types.
GEOCODING_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
GEOCODING_CACHE_TTL_SECONDS = 900
GEOCODING_CACHE_MAX_ITEMS = 200

MODEL_FEATURES = [
    "tmax_today_c",
    "tmax_3day_mean_c",
    "tmax_7day_mean_c",
    "tmean_today_c",
    "tmin_today_c",
    "humidity_today_pct",
    "day_of_year_sin",
    "day_of_year_cos",
]

app = FastAPI(
    title="HeatLens API",
    description=(
        "Urban climate analysis using real ERA5-Land historical weather reanalysis "
        "and optional OpenStreetMap context. No synthetic data is loaded."
    ),
)

cors_origins = [
    origin.strip()
    for origin in os.getenv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type"],
)


class LocationIngestRequest(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    timezone: str = Field(default="auto", min_length=1, max_length=64)
    start_date: date = Field(default=date(2023, 1, 1))
    end_date: date = Field(default=date(2025, 12, 31))


class OSMIngestRequest(BaseModel):
    south: float = Field(ge=-90, le=90)
    west: float = Field(ge=-180, le=180)
    north: float = Field(ge=-90, le=90)
    east: float = Field(ge=-180, le=180)


def _require_data() -> pd.DataFrame:
    if DATA.empty:
        raise HTTPException(
            status_code=409,
            detail="No climate data is loaded. Search for a city and select it to begin.",
        )
    return DATA.copy(deep=True)


def _coordinate_grid(latitude: float, longitude: float) -> tuple[list[float], list[float], dict[str, float]]:
    """Build a 4 × 5 ERA5-Land request grid around a globally selected city.

    The nominal spacing is about 11 km in each direction. Longitude spacing
    is adjusted for latitude because degrees of longitude shrink toward the poles.
    Open-Meteo returns the actual native grid coordinates used for each cell.
    """
    latitude = max(-89.5, min(89.5, float(latitude)))
    longitude = ((float(longitude) + 180.0) % 360.0) - 180.0
    cos_lat = max(abs(math.cos(math.radians(latitude))), 0.02)
    lon_step = min(5.0, 0.1 / cos_lat)
    lat_offsets = [-0.15, -0.05, 0.05, 0.15]
    lon_offsets = [-0.20, -0.10, 0.0, 0.10, 0.20]
    latitudes: list[float] = []
    longitudes: list[float] = []
    for lat_offset in lat_offsets:
        cell_lat = max(-89.9, min(89.9, latitude + lat_offset))
        for lon_offset in lon_offsets:
            cell_lon = ((longitude + lon_offset * lon_step + 180.0) % 360.0) - 180.0
            latitudes.append(round(cell_lat, 4))
            longitudes.append(round(cell_lon, 4))

    south = max(-89.9, latitude - 0.22)
    north = min(89.9, latitude + 0.22)
    # A west value greater than east represents a study area crossing ±180°.
    # The OSM ingestion route splits that wrapped box into two valid queries.
    west = ((longitude - 0.22 * lon_step + 180.0) % 360.0) - 180.0
    east = ((longitude + 0.22 * lon_step + 180.0) % 360.0) - 180.0
    bbox = {"south": round(south, 5), "west": round(west, 5),
            "north": round(north, 5), "east": round(east, 5)}
    return latitudes, longitudes, bbox


def parse_open_meteo(payload: Any) -> pd.DataFrame:
    """Convert Open-Meteo multi-coordinate daily JSON to long-form records."""
    items = payload if isinstance(payload, list) else [payload]
    records: list[dict[str, Any]] = []
    for item in items:
        daily = item.get("daily") or {}
        times = daily.get("time") or []
        lat = item.get("latitude")
        lon = item.get("longitude")
        if lat is None or lon is None or not times:
            continue
        cell_id = f"ERA5-{float(lat):.3f}-{float(lon):.3f}"
        arrays = {key: daily.get(key) or [] for key in DAILY_VARIABLES}
        for idx, day in enumerate(times):
            row: dict[str, Any] = {
                "grid_id": cell_id,
                "latitude": float(lat),
                "longitude": float(lon),
                "date": day,
            }
            for key, values in arrays.items():
                value = values[idx] if idx < len(values) else None
                row[key] = None if value is None else float(value)
            records.append(row)

    if not records:
        raise ValueError("The data provider returned no daily records for the requested area and dates.")

    frame = pd.DataFrame.from_records(records)
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce")
    numeric = DAILY_VARIABLES
    for column in numeric:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame = frame.dropna(subset=["date", "temperature_2m_mean", "temperature_2m_max"])
    frame = frame.drop_duplicates(subset=["grid_id", "date"]).sort_values(["grid_id", "date"])
    if frame.empty:
        raise ValueError("The provider returned records, but none had usable temperature values.")
    return frame.reset_index(drop=True)


def grid_summary(frame: pd.DataFrame) -> list[dict[str, Any]]:
    result = []
    for grid_id, group in frame.groupby("grid_id", sort=True):
        result.append({
            "grid_id": str(grid_id),
            "latitude": float(group["latitude"].iloc[0]),
            "longitude": float(group["longitude"].iloc[0]),
            "mean_air_temp_c": round(float(group["temperature_2m_mean"].mean()), 2),
            "mean_daily_max_c": round(float(group["temperature_2m_max"].mean()), 2),
            "highest_daily_max_c": round(float(group["temperature_2m_max"].max()), 2),
            "heat_days_40c": int((group["temperature_2m_max"] >= 40.0).sum()),
            "mean_relative_humidity_pct": round(float(group["relative_humidity_2m_mean"].mean()), 2)
                if group["relative_humidity_2m_mean"].notna().any() else None,
            "daily_records": int(len(group)),
        })
    return result


def make_forecast_features(frame: pd.DataFrame) -> pd.DataFrame:
    chunks: list[pd.DataFrame] = []
    for _, group in frame.sort_values("date").groupby("grid_id", sort=False):
        g = group.sort_values("date").copy()
        g["tmax_today_c"] = g["temperature_2m_max"]
        g["tmax_3day_mean_c"] = g["temperature_2m_max"].rolling(3, min_periods=3).mean()
        g["tmax_7day_mean_c"] = g["temperature_2m_max"].rolling(7, min_periods=7).mean()
        g["tmean_today_c"] = g["temperature_2m_mean"]
        g["tmin_today_c"] = g["temperature_2m_min"]
        g["humidity_today_pct"] = g["relative_humidity_2m_mean"]
        next_date = g["date"].shift(-1)
        next_doy = next_date.dt.dayofyear
        g["day_of_year_sin"] = np.sin(2 * np.pi * next_doy / 365.25)
        g["day_of_year_cos"] = np.cos(2 * np.pi * next_doy / 365.25)
        g["target_next_day_max_c"] = g["temperature_2m_max"].shift(-1)
        g["target_date"] = next_date
        chunks.append(g)
    if not chunks:
        return pd.DataFrame()
    features = pd.concat(chunks, ignore_index=True)
    return features.dropna(subset=MODEL_FEATURES + ["target_next_day_max_c", "target_date"])


def model_report(frame: pd.DataFrame) -> dict[str, Any]:
    features = make_forecast_features(frame)
    if len(features) < 100:
        raise HTTPException(status_code=422, detail="Not enough continuous daily records to evaluate the next-day model.")
    unique_dates = sorted(features["target_date"].unique())
    split_idx = max(1, min(len(unique_dates) - 1, int(len(unique_dates) * 0.8)))
    split_date = pd.Timestamp(unique_dates[split_idx])
    train = features[features["target_date"] < split_date]
    test = features[features["target_date"] >= split_date]
    if len(train) < 50 or len(test) < 20:
        raise HTTPException(status_code=422, detail="Not enough records on both sides of the temporal validation split.")
    x_train, y_train = train[MODEL_FEATURES], train["target_next_day_max_c"]
    x_test, y_test = test[MODEL_FEATURES], test["target_next_day_max_c"]

    baseline = test["tmax_today_c"].to_numpy()
    linear = LinearRegression().fit(x_train, y_train)
    linear_pred = linear.predict(x_test)
    forest = RandomForestRegressor(
        n_estimators=160, max_depth=12, min_samples_leaf=3,
        random_state=42, n_jobs=1,
    ).fit(x_train, y_train)
    forest_pred = forest.predict(x_test)
    linear_mae = float(mean_absolute_error(y_test, linear_pred))
    forest_mae = float(mean_absolute_error(y_test, forest_pred))
    use_forest = forest_mae <= linear_mae
    predictions = forest_pred if use_forest else linear_pred
    selected = "RandomForestRegressor" if use_forest else "LinearRegression"

    importances: list[dict[str, Any]] = []
    if use_forest:
        importance = permutation_importance(
            forest, x_test, y_test, n_repeats=4, random_state=42,
            scoring="neg_mean_absolute_error", n_jobs=1,
        )
        importances = [
            {"feature": name, "importance": round(float(value), 5)}
            for name, value in sorted(
                zip(MODEL_FEATURES, importance.importances_mean),
                key=lambda pair: pair[1], reverse=True,
            )
        ]
    else:
        importances = [
            {"feature": name, "importance": round(abs(float(value)), 5)}
            for name, value in sorted(
                zip(MODEL_FEATURES, linear.coef_),
                key=lambda pair: abs(pair[1]), reverse=True,
            )
        ]

    return {
        "model": selected,
        "target": "next_day_temperature_2m_max",
        "features": MODEL_FEATURES,
        "metrics": {
            "mae_c": round(float(mean_absolute_error(y_test, predictions)), 3),
            "rmse_c": round(float(np.sqrt(mean_squared_error(y_test, predictions))), 3),
            "r2": round(float(r2_score(y_test, predictions)), 3),
            "naive_persistence_mae_c": round(float(mean_absolute_error(y_test, baseline)), 3),
            "train_records": int(len(train)),
            "test_records": int(len(test)),
            "temporal_split_date": split_date.date().isoformat(),
        },
        "feature_importance": importances,
        "validation_note": "Chronological holdout: earlier dates train the model; later dates test it. It is not a citywide operational forecast.",
        "data_caveat": "ERA5-Land is gridded weather reanalysis, not satellite land-surface temperature or direct station observations.",
    }


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "data_loaded": not DATA.empty,
        "data_source": DATA_METADATA.get("data_source", "not_loaded"),
    }


@app.get("/api/metadata")
def metadata() -> dict[str, Any]:
    return {
        "app": "HeatLens",
        "data_loaded": not DATA.empty,
        "data_source": DATA_METADATA.get("data_source", "not_loaded"),
        "data_source_url": DATA_METADATA.get("data_source_url", OPEN_METEO_DOCS),
        "license": DATA_METADATA.get("license", "CC BY 4.0"),
        "model": DATA_METADATA.get("model", "ERA5-Land"),
        "resolution": DATA_METADATA.get("resolution", "0.1° grid (~11 km north–south; east–west spacing varies by latitude)"),
        "start_date": DATA_METADATA.get("start_date"),
        "end_date": DATA_METADATA.get("end_date"),
        "location": DATA_METADATA.get("location"),
        "study_area": DATA_METADATA.get("study_area"),
        "study_bbox": DATA_METADATA.get("study_bbox"),
        "caveat": (
            "ERA5-Land values are gridded near-surface air-weather reanalysis. They are not "
            "satellite land-surface temperature (LST), neighbourhood measurements, or direct station observations."
        ),
        "privacy": "Ingested records are held in backend process memory only and are not written to disk.",
        "osm_loaded": bool(OSM_FEATURES),
        "osm_feature_count": len(OSM_FEATURES),
    }


@app.get("/api/locations/search")
async def search_locations(name: str) -> dict[str, Any]:
    query = " ".join(name.split())
    if len(query) < 2:
        return {"results": []}

    cache_key = query.casefold()
    cached = GEOCODING_CACHE.get(cache_key)
    now = time.monotonic()
    if cached and now - cached[0] < GEOCODING_CACHE_TTL_SECONDS:
        return {"results": cached[1], "cached": True}

    # Retry transient rate-limit/provider errors. The frontend also cancels
    # obsolete searches and waits for typing to pause before calling this route.
    payload: dict[str, Any] | None = None
    last_error: Exception | None = None
    async with httpx.AsyncClient(timeout=httpx.Timeout(8.0, connect=3.0), headers={
        "User-Agent": "HeatLens (open climate data explorer)"
    }) as client:
        for attempt in range(3):
            try:
                response = await client.get(GEOCODING_URL, params={
                    "name": query, "count": 10, "language": "en", "format": "json"
                })
                if response.status_code == 429 or response.status_code in {500, 502, 503, 504}:
                    response.raise_for_status()
                response.raise_for_status()
                payload = response.json()
                break
            except httpx.HTTPStatusError as exc:
                last_error = exc
                if exc.response.status_code not in {429, 500, 502, 503, 504} or attempt == 2:
                    raise HTTPException(
                        status_code=502,
                        detail=f"Location search provider returned HTTP {exc.response.status_code}. Please retry."
                    ) from exc
            except (httpx.TimeoutException, httpx.NetworkError, ValueError) as exc:
                last_error = exc
                if attempt == 2:
                    raise HTTPException(
                        status_code=502,
                        detail="The location service did not respond. Please try the search again."
                    ) from exc
            await asyncio.sleep(0.4 * (attempt + 1))

    if payload is None:
        raise HTTPException(status_code=502, detail="Location search is temporarily unavailable. Please retry.") from last_error

    results = []
    for item in payload.get("results") or []:
        if item.get("latitude") is None or item.get("longitude") is None:
            continue
        name_part = str(item.get("name") or "")
        admin = str(item.get("admin1") or "")
        country = str(item.get("country") or "")
        label = ", ".join(part for part in [name_part, admin, country] if part)
        results.append({
            "id": item.get("id"), "name": name_part, "admin1": admin,
            "country": country, "country_code": item.get("country_code"),
            "latitude": float(item["latitude"]), "longitude": float(item["longitude"]),
            "timezone": item.get("timezone") or "auto", "label": label,
            "feature_code": item.get("feature_code"),
        })

    # Put an exact or prefix name match first without discarding other valid
    # places with similar names in other countries.
    folded_query = query.casefold()
    results.sort(key=lambda item: (
        0 if item["name"].casefold() == folded_query else
        1 if item["name"].casefold().startswith(folded_query) else 2
    ))

    if len(GEOCODING_CACHE) >= GEOCODING_CACHE_MAX_ITEMS:
        oldest_key = min(GEOCODING_CACHE, key=lambda key: GEOCODING_CACHE[key][0])
        GEOCODING_CACHE.pop(oldest_key, None)
    GEOCODING_CACHE[cache_key] = (time.monotonic(), results)
    return {"results": results, "cached": False}


@app.post("/api/ingest/location")
async def ingest_location(request: LocationIngestRequest) -> dict[str, Any]:
    global DATA, DATA_METADATA, OSM_FEATURES
    if request.start_date > request.end_date:
        raise HTTPException(status_code=400, detail="start_date must be on or before end_date.")
    if (request.end_date - request.start_date).days > 1100:
        raise HTTPException(status_code=400, detail="Choose a period of 3 years or less to keep the request lightweight.")
    if request.end_date >= date.today():
        raise HTTPException(status_code=400, detail="Choose a completed historical date. The archive may lag the current date.")

    latitudes, longitudes, study_bbox = _coordinate_grid(request.latitude, request.longitude)
    params = {
        "latitude": ",".join(f"{value:.2f}" for value in latitudes),
        "longitude": ",".join(f"{value:.2f}" for value in longitudes),
        "start_date": request.start_date.isoformat(),
        "end_date": request.end_date.isoformat(),
        "daily": ",".join(DAILY_VARIABLES),
        "timezone": request.timezone or "auto",
        "models": "era5_land",
    }
    try:
        payload = None
        async with httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=15.0), headers={
            "User-Agent": "HeatLens (open climate data explorer)"
        }) as client:
            for attempt in range(3):
                try:
                    response = await client.get(OPEN_METEO_URL, params=params)
                    response.raise_for_status()
                    try:
                        payload = response.json()
                    except ValueError:
                        if attempt == 2:
                            raise
                        await asyncio.sleep(1.0 * (attempt + 1))
                        continue
                    break
                except httpx.HTTPStatusError as exc:
                    # Open-Meteo may briefly rate-limit a multi-coordinate,
                    # multi-year archive request. Retry only transient statuses.
                    if exc.response.status_code not in {429, 500, 502, 503, 504} or attempt == 2:
                        detail = exc.response.text[:500]
                        raise HTTPException(
                            status_code=502,
                            detail=f"Open-Meteo returned HTTP {exc.response.status_code}: {detail}"
                        ) from exc
                except (httpx.TimeoutException, httpx.NetworkError):
                    if attempt == 2:
                        raise
                await asyncio.sleep(1.0 * (attempt + 1))
        if payload is None:
            raise ValueError("The climate data provider returned no response after retries.")
        new_data = parse_open_meteo(payload)
    except HTTPException:
        raise
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        message = str(exc).strip() or exc.__class__.__name__
        raise HTTPException(
            status_code=502,
            detail=f"Could not ingest real ERA5-Land data: {message}. Please retry the city selection."
        ) from exc

    DATA = new_data
    OSM_FEATURES = []
    location_label = request.name.strip()
    DATA_METADATA = {
        "data_source": "Open-Meteo Historical Weather API — ERA5-Land reanalysis",
        "data_source_url": OPEN_METEO_DOCS,
        "license": "CC BY 4.0",
        "model": "ERA5-Land",
        "resolution": "0.1° grid (~11 km north–south; east–west spacing varies by latitude)",
        "location": {
            "name": location_label,
            "label": location_label,
            "latitude": request.latitude,
            "longitude": request.longitude,
            "timezone": request.timezone or "auto",
        },
        "study_area": f"ERA5-Land grid centred on {location_label}; not a municipal boundary",
        "start_date": request.start_date.isoformat(),
        "end_date": request.end_date.isoformat(),
        "ingested_at_utc": pd.Timestamp.utcnow().isoformat(),
        "study_bbox": study_bbox,
    }
    return {
        "message": f"ERA5-Land historical data loaded for {location_label}.",
        "location": DATA_METADATA["location"],
        "study_bbox": study_bbox,
        "records": int(len(DATA)),
        "grid_cells": int(DATA["grid_id"].nunique()),
        "start_date": request.start_date.isoformat(),
        "end_date": request.end_date.isoformat(),
        "source": DATA_METADATA["data_source"],
        "resolution": DATA_METADATA["resolution"],
        "caveat": "These are reanalysis air-weather values, not satellite land-surface temperature or direct station measurements.",
    }


@app.post("/api/ingest/osm")
async def ingest_osm(request: OSMIngestRequest) -> dict[str, Any]:
    global OSM_FEATURES
    if request.south >= request.north or request.west == request.east:
        raise HTTPException(status_code=400, detail="Invalid bounding box.")

    # Overpass bounding boxes cannot cross the international date line in one
    # request. Split a wrapped study area into eastern and western halves.
    if request.west < request.east:
        boxes = [(request.south, request.west, request.north, request.east)]
    else:
        boxes = [
            (request.south, request.west, request.north, 180.0),
            (request.south, -180.0, request.north, request.east),
        ]
    clauses = []
    for south, west, north, east in boxes:
        bbox = f"{south},{west},{north},{east}"
        clauses.append(f"""
  node[\"place\"~\"suburb|neighbourhood|quarter|locality\"]({bbox});
  node[\"amenity\"~\"hospital|clinic|doctors\"]({bbox});
  way[\"amenity\"~\"hospital|clinic\"]({bbox});
  relation[\"amenity\"=\"hospital\"]({bbox});
  node[\"leisure\"=\"park\"]({bbox});
  way[\"leisure\"=\"park\"]({bbox});
  relation[\"leisure\"=\"park\"]({bbox});""")
    query = "[out:json][timeout:35];\n(\n" + "\n".join(clauses) + "\n);\nout center tags;"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(50.0), headers={
            "User-Agent": "HeatLens (open geospatial data explorer)"
        }) as client:
            response = await client.post(OVERPASS_URL, data={"data": query})
            response.raise_for_status()
            payload = response.json()
    except httpx.HTTPStatusError as exc:
        raise HTTPException(status_code=502, detail=f"Overpass API returned HTTP {exc.response.status_code}. Try again later.") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=f"Could not fetch OpenStreetMap features: {exc}") from exc

    features: list[dict[str, Any]] = []
    for element in payload.get("elements", []):
        tags = element.get("tags") or {}
        location = element if "lat" in element and "lon" in element else element.get("center") or {}
        if "lat" not in location or "lon" not in location:
            continue
        name = tags.get("name") or tags.get("name:en") or f"OSM {element.get('type')} {element.get('id')}"
        place = tags.get("place")
        amenity = tags.get("amenity")
        leisure = tags.get("leisure")
        if place:
            category = "locality"
        elif amenity in {"hospital", "clinic", "doctors"}:
            category = "healthcare"
        elif leisure == "park":
            category = "park"
        else:
            continue
        features.append({
            "osm_id": f"{element.get('type')}/{element.get('id')}",
            "name": str(name),
            "category": category,
            "latitude": float(location["lat"]),
            "longitude": float(location["lon"]),
            "source": "OpenStreetMap",
        })
    # Deduplicate by OSM element; Overpass may include nested relation and way records.
    unique = {feature["osm_id"]: feature for feature in features}
    OSM_FEATURES = list(unique.values())
    counts = pd.Series([item["category"] for item in OSM_FEATURES]).value_counts().to_dict() if OSM_FEATURES else {}
    return {
        "message": "OpenStreetMap features loaded into backend memory.",
        "features": len(OSM_FEATURES),
        "counts": counts,
        "attribution": OSM_ATTRIBUTION,
        "license": "Open Database License (ODbL)",
    }


@app.get("/api/osm/features")
def osm_features() -> list[dict[str, Any]]:
    return OSM_FEATURES


@app.get("/api/summary")
def summary() -> dict[str, Any]:
    frame = _require_data()
    per_cell = grid_summary(frame)
    cell_heat_days = sum(item["heat_days_40c"] for item in per_cell)
    return {
        "grid_cells": len(per_cell),
        "daily_grid_records": int(len(frame)),
        "mean_air_temp_c": round(float(frame["temperature_2m_mean"].mean()), 2),
        "mean_daily_max_c": round(float(frame["temperature_2m_max"].mean()), 2),
        "highest_daily_max_c": round(float(frame["temperature_2m_max"].max()), 2),
        "mean_relative_humidity_pct": (
            round(float(frame["relative_humidity_2m_mean"].mean()), 2)
            if frame["relative_humidity_2m_mean"].notna().any() else None
        ),
        "cell_days_at_or_above_40c": int(cell_heat_days),
        "period_start": frame["date"].min().date().isoformat(),
        "period_end": frame["date"].max().date().isoformat(),
        "source": DATA_METADATA.get("data_source"),
    }


@app.get("/api/grid-cells")
def grid_cells() -> list[dict[str, Any]]:
    return grid_summary(_require_data())


@app.get("/api/trends")
def trends() -> list[dict[str, Any]]:
    frame = _require_data()
    copy = frame.copy()
    copy["month"] = copy["date"].dt.strftime("%Y-%m")
    grouped = copy.groupby("month", sort=True).agg(
        mean_temp_c=("temperature_2m_mean", "mean"),
        mean_daily_max_c=("temperature_2m_max", "mean"),
        max_daily_max_c=("temperature_2m_max", "max"),
        mean_humidity_pct=("relative_humidity_2m_mean", "mean"),
    ).reset_index()
    return grouped.round(2).replace({np.nan: None}).to_dict(orient="records")


@app.get("/api/model/metrics")
def model_metrics() -> dict[str, Any]:
    return model_report(_require_data())


@app.get("/api/planning/heat-screen")
def heat_screen(threshold_c: float = 40.0) -> dict[str, Any]:
    if not 25 <= threshold_c <= 55:
        raise HTTPException(status_code=400, detail="threshold_c must be between 25 and 55.")
    frame = _require_data()
    ranked = []
    for grid_id, group in frame.groupby("grid_id", sort=False):
        ranked.append({
            "grid_id": str(grid_id),
            "latitude": float(group["latitude"].iloc[0]),
            "longitude": float(group["longitude"].iloc[0]),
            "days_at_or_above_threshold": int((group["temperature_2m_max"] >= threshold_c).sum()),
            "highest_daily_max_c": round(float(group["temperature_2m_max"].max()), 2),
            "mean_daily_max_c": round(float(group["temperature_2m_max"].mean()), 2),
        })
    ranked.sort(key=lambda item: item["days_at_or_above_threshold"], reverse=True)
    return {
        "threshold_c": threshold_c,
        "method": "Count of ERA5-Land daily maximum near-surface air-temperature values at or above the selected threshold per grid cell.",
        "note": "Threshold-day counts are a screening metric based on gridded air-temperature reanalysis.",
        "grid_cells": ranked,
    }


@app.get("/api/export/powerbi.csv")
def export_powerbi() -> StreamingResponse:
    frame = _require_data().copy()
    frame["date"] = frame["date"].dt.strftime("%Y-%m-%d")
    buffer = io.StringIO()
    frame.to_csv(buffer, index=False)
    buffer.seek(0)
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=heatlens_era5_land_daily.csv"},
    )


@app.get("/api/export/geojson")
def export_geojson() -> Response:
    features = []
    for row in grid_summary(_require_data()):
        properties = {key: value for key, value in row.items() if key not in {"latitude", "longitude"}}
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [row["longitude"], row["latitude"]]},
            "properties": properties,
        })
    body = json.dumps({"type": "FeatureCollection", "features": features}, allow_nan=False)
    return Response(
        content=body,
        media_type="application/geo+json",
        headers={"Content-Disposition": "attachment; filename=heatlens_era5_land_grid.geojson"},
    )
