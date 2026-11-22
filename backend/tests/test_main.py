from datetime import date

import httpx
import pandas as pd
from fastapi.testclient import TestClient

import main

client = TestClient(main.app)


def test_health_starts_without_demo_data():
    main.DATA = pd.DataFrame()
    main.DATA_METADATA = {}
    response = client.get('/api/health')
    assert response.status_code == 200
    assert response.json()['data_loaded'] is False
    assert response.json()['data_source'] == 'not_loaded'


def test_summary_requires_real_ingestion():
    main.DATA = pd.DataFrame()
    response = client.get('/api/summary')
    assert response.status_code == 409
    assert 'No climate data is loaded' in response.json()['detail']


def test_parse_open_meteo_payload():
    payload = [{
        'latitude': 17.4,
        'longitude': 78.5,
        'daily': {
            'time': ['2025-01-01', '2025-01-02'],
            'temperature_2m_mean': [24.1, 24.8],
            'temperature_2m_max': [30.5, 31.2],
            'temperature_2m_min': [18.2, 18.6],
            'relative_humidity_2m_mean': [55.0, 58.0],
        },
    }]
    frame = main.parse_open_meteo(payload)
    assert len(frame) == 2
    assert frame['grid_id'].nunique() == 1
    assert frame.iloc[0]['temperature_2m_max'] == 30.5
    assert str(frame.iloc[0]['date'].date()) == '2025-01-01'


def test_grid_summary_aggregates_real_fields():
    payload = [{
        'latitude': 17.4,
        'longitude': 78.5,
        'daily': {
            'time': ['2025-01-01', '2025-01-02'],
            'temperature_2m_mean': [24.0, 25.0],
            'temperature_2m_max': [39.0, 41.0],
            'temperature_2m_min': [18.0, 19.0],
            'relative_humidity_2m_mean': [55.0, 60.0],
        },
    }]
    frame = main.parse_open_meteo(payload)
    summary = main.grid_summary(frame)
    assert len(summary) == 1
    assert summary[0]['heat_days_40c'] == 1
    assert summary[0]['mean_daily_max_c'] == 40.0


def test_forecast_features_use_next_day_target():
    dates = pd.date_range('2025-01-01', periods=12, freq='D')
    frame = pd.DataFrame({
        'grid_id': ['G1'] * len(dates),
        'latitude': [17.4] * len(dates),
        'longitude': [78.5] * len(dates),
        'date': dates,
        'temperature_2m_mean': [25 + i * 0.1 for i in range(len(dates))],
        'temperature_2m_max': [31 + i * 0.2 for i in range(len(dates))],
        'temperature_2m_min': [18 + i * 0.1 for i in range(len(dates))],
        'relative_humidity_2m_mean': [50 + i for i in range(len(dates))],
    })
    features = main.make_forecast_features(frame)
    assert not features.empty
    first = features.iloc[0]
    assert first['target_next_day_max_c'] == frame.iloc[7]['temperature_2m_max']
    assert first['target_date'] == frame.iloc[7]['date']


def test_invalid_heat_threshold_is_rejected():
    response = client.get('/api/planning/heat-screen?threshold_c=80')
    assert response.status_code == 400


def test_metadata_never_claims_synthetic_default():
    main.DATA = pd.DataFrame()
    main.DATA_METADATA = {}
    response = client.get('/api/metadata')
    assert response.status_code == 200
    body = response.json()
    assert body['data_loaded'] is False
    assert body['data_source'] == 'not_loaded'


def test_coordinate_grid_is_generated_for_selected_global_location():
    latitudes, longitudes, bbox = main._coordinate_grid(48.8566, 2.3522)
    assert len(latitudes) == 20
    assert len(longitudes) == 20
    assert abs(sum(latitudes) / len(latitudes) - 48.8566) < 0.01
    assert abs(sum(longitudes) / len(longitudes) - 2.3522) < 0.01
    assert bbox['south'] < 48.8566 < bbox['north']
    assert bbox['west'] < 2.3522 < bbox['east']


def test_coordinate_grid_supports_southern_hemisphere_and_date_line_wrapping():
    latitudes, longitudes, bbox = main._coordinate_grid(-37.8136, 144.9631)
    assert len(latitudes) == len(longitudes) == 20
    assert all(-90 <= value <= 90 for value in latitudes)
    assert all(-180 <= value <= 180 for value in longitudes)
    assert bbox['south'] < -37.8136 < bbox['north']


def test_metadata_has_no_fixed_default_study_area():
    main.DATA = pd.DataFrame()
    main.DATA_METADATA = {}
    body = client.get('/api/metadata').json()
    assert body['data_loaded'] is False
    assert body['location'] is None


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload
        self.status_code = 200
        self.text = "ok"

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class _FakeAsyncClient:
    last_request = None
    payload = [{
        "latitude": 48.9,
        "longitude": 2.3,
        "daily": {
            "time": ["2025-01-01", "2025-01-02"],
            "temperature_2m_mean": [7.0, 8.0],
            "temperature_2m_max": [10.0, 11.0],
            "temperature_2m_min": [3.0, 4.0],
            "relative_humidity_2m_mean": [70.0, 68.0],
        },
    }]

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def get(self, url, params=None):
        self.__class__.last_request = {"url": url, "params": params}
        return _FakeResponse(self.payload)


def test_location_ingestion_uses_selected_global_coordinates(monkeypatch):
    monkeypatch.setattr(main.httpx, "AsyncClient", _FakeAsyncClient)
    main.DATA = pd.DataFrame()
    main.DATA_METADATA = {}
    main.OSM_FEATURES = []

    response = client.post("/api/ingest/location", json={
        "name": "Paris, Ile-de-France, France",
        "latitude": 48.8566,
        "longitude": 2.3522,
        "timezone": "Europe/Paris",
        "start_date": "2025-01-01",
        "end_date": "2025-01-07",
    })

    assert response.status_code == 200
    assert response.json()["location"]["name"].startswith("Paris")
    params = _FakeAsyncClient.last_request["params"]
    assert params["timezone"] == "Europe/Paris"
    assert "48." in params["latitude"]
    assert "2." in params["longitude"]
    assert main.DATA_METADATA["study_bbox"]["south"] < 48.8566
    assert main.DATA_METADATA["study_bbox"]["north"] > 48.8566


def test_location_search_returns_global_geocoding_results(monkeypatch):
    class GeocodingClient(_FakeAsyncClient):
        payload = {
            "results": [{
                "id": 2988507,
                "name": "Paris",
                "admin1": "Ile-de-France",
                "country": "France",
                "country_code": "FR",
                "latitude": 48.8566,
                "longitude": 2.3522,
                "timezone": "Europe/Paris",
            }]
        }

    monkeypatch.setattr(main.httpx, "AsyncClient", GeocodingClient)
    response = client.get("/api/locations/search?name=Paris")
    assert response.status_code == 200
    result = response.json()["results"][0]
    assert result["label"] == "Paris, Ile-de-France, France"
    assert result["latitude"] == 48.8566
    assert result["timezone"] == "Europe/Paris"
    assert GeocodingClient.last_request["params"]["name"] == "Paris"



def test_coordinate_grid_wraps_study_bbox_across_international_date_line():
    _, _, bbox = main._coordinate_grid(1.3, 179.99)
    assert bbox["west"] > bbox["east"]
    assert -180 <= bbox["west"] <= 180
    assert -180 <= bbox["east"] <= 180


def test_osm_ingestion_splits_date_line_study_area(monkeypatch):
    class OSMClient:
        query = ""

        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, data=None):
            self.__class__.query = data["data"]
            return _FakeResponse({"elements": []})

    monkeypatch.setattr(main.httpx, "AsyncClient", OSMClient)
    response = client.post("/api/ingest/osm", json={
        "south": 1.08, "west": 179.9, "north": 1.52, "east": -179.9,
    })
    assert response.status_code == 200
    assert "1.08,179.9,1.52,180.0" in OSMClient.query
    assert "1.08,-180.0,1.52,-179.9" in OSMClient.query


def test_location_search_uses_cache_for_repeated_exact_query(monkeypatch):
    class GeocodingClient(_FakeAsyncClient):
        calls = 0
        payload = {
            "results": [{
                "id": 2988507,
                "name": "Paris",
                "admin1": "Ile-de-France",
                "country": "France",
                "country_code": "FR",
                "latitude": 48.8566,
                "longitude": 2.3522,
                "timezone": "Europe/Paris",
            }]
        }

        async def get(self, url, params=None):
            self.__class__.calls += 1
            return _FakeResponse(self.payload)

    monkeypatch.setattr(main.httpx, "AsyncClient", GeocodingClient)
    main.GEOCODING_CACHE.pop("paris", None)
    first = client.get("/api/locations/search?name=Paris")
    second = client.get("/api/locations/search?name=  PARIS  ")

    assert first.status_code == second.status_code == 200
    assert second.json()["results"][0]["name"] == "Paris"
    assert GeocodingClient.calls == 1
    assert second.json()["cached"] is True


def test_location_search_retries_temporary_provider_failure(monkeypatch):
    class FlakyGeocodingClient(_FakeAsyncClient):
        calls = 0
        payload = {
            "results": [{
                "id": 2988507,
                "name": "Paris",
                "admin1": "Ile-de-France",
                "country": "France",
                "country_code": "FR",
                "latitude": 48.8566,
                "longitude": 2.3522,
                "timezone": "Europe/Paris",
            }]
        }

        async def get(self, url, params=None):
            self.__class__.calls += 1
            if self.__class__.calls == 1:
                request = httpx.Request("GET", url)
                response = httpx.Response(503, request=request, text="temporarily unavailable")
                raise httpx.HTTPStatusError("temporary", request=request, response=response)
            return _FakeResponse(self.payload)

    monkeypatch.setattr(main.httpx, "AsyncClient", FlakyGeocodingClient)
    main.GEOCODING_CACHE.pop("retry-paris", None)
    response = client.get("/api/locations/search?name=retry-paris")
    assert response.status_code == 200
    assert response.json()["results"][0]["name"] == "Paris"
    assert FlakyGeocodingClient.calls == 2


def test_location_ingestion_retries_temporary_provider_failure(monkeypatch):
    class FlakyClimateClient(_FakeAsyncClient):
        calls = 0

        async def get(self, url, params=None):
            self.__class__.calls += 1
            if self.__class__.calls == 1:
                request = httpx.Request("GET", url)
                response = httpx.Response(503, request=request, text="temporarily unavailable")
                raise httpx.HTTPStatusError("temporary", request=request, response=response)
            return _FakeResponse(self.payload)

    monkeypatch.setattr(main.httpx, "AsyncClient", FlakyClimateClient)
    main.DATA = pd.DataFrame()
    main.DATA_METADATA = {}
    main.OSM_FEATURES = []
    response = client.post("/api/ingest/location", json={
        "name": "Paris, France",
        "latitude": 48.8566,
        "longitude": 2.3522,
        "timezone": "Europe/Paris",
        "start_date": "2025-01-01",
        "end_date": "2025-01-07",
    })

    assert response.status_code == 200
    assert response.json()["location"]["name"] == "Paris, France"
    assert FlakyClimateClient.calls == 2
