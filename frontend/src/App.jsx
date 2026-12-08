import { Component, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity, AlertTriangle, ArrowDownToLine, BarChart3, BrainCircuit,
  ChevronRight, Database, FileSpreadsheet,
  Flame, Layers3, Map as MapIcon, MapPin, RefreshCw, Search, Trees,
} from 'lucide-react';
import {
  Bar, BarChart, CartesianGrid, Line, LineChart,
  ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import {
  CircleMarker, MapContainer, useMap, Tooltip as MapTooltip,
} from 'react-leaflet';
import { maplibreGL } from '@maplibre/maplibre-gl-leaflet';
import { setWorkerUrl } from 'maplibre-gl';
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url';
import 'maplibre-gl/dist/maplibre-gl.css';

// OpenFreeMap supplies keyless vector basemaps; attribution is shown below the map.
setWorkerUrl(workerUrl);

function OpenFreeMapLayer() {
  const map = useMap();
  useEffect(() => {
    const layer = maplibreGL({ style: 'https://tiles.openfreemap.org/styles/positron' });
    layer.addTo(map);
    return () => layer.remove();
  }, [map]);
  return null;
}

const API_BASE = (import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000').replace(/\/$/, '');
const LOCATION_SEARCH_CACHE = new Map();
const navItems = [
  { id: 'overview', label: 'Overview', icon: BarChart3 },
  { id: 'map', label: 'Explore map', icon: MapIcon },
  { id: 'science', label: 'Climate analytics', icon: BrainCircuit },
  { id: 'planning', label: 'Heat planning', icon: Trees },
  { id: 'data', label: 'Data & exports', icon: Database },
];

async function api(path, options = {}) {
  const response = await fetch(`${API_BASE}${path}`, options);
  const type = response.headers.get('content-type') || '';
  const payload = type.includes('application/json') ? await response.json() : await response.text();
  if (!response.ok) {
    const detail = typeof payload === 'object' ? payload.detail : payload;
    throw new Error(detail || `Request failed (${response.status})`);
  }
  return payload;
}

const num = (value, digits = 1) => value == null ? '—' : Number(value).toLocaleString('en-IN', {
  maximumFractionDigits: digits,
  minimumFractionDigits: digits,
});
const tempColor = (value) => value >= 40 ? '#e85e46' : value >= 36 ? '#e5a33d' : '#269d86';

function StatCard({ label, value, suffix = '', detail, icon: Icon, tone = 'blue' }) {
  return (
    <article className="stat-card">
      <div className={`stat-icon ${tone}`}><Icon size={18} /></div>
      <div className="stat-label">{label}</div>
      <div className="stat-value">{value}{suffix && <span>{suffix}</span>}</div>
      <div className="stat-detail">{detail}</div>
    </article>
  );
}

function SectionTitle({ eyebrow, title, subtitle, right }) {
  return (
    <div className="section-title-row">
      <div>
        <div className="eyebrow">{eyebrow}</div>
        <h2>{title}</h2>
        {subtitle && <p>{subtitle}</p>}
      </div>
      {right}
    </div>
  );
}

function Notice({ type = 'error', children }) {
  return (
    <div className={`notice ${type}`} role="alert">
      <AlertTriangle size={16} />
      <span>{children}</span>
    </div>
  );
}

// Keep a single page component error from taking down the entire application.
// This also gives the visitor a visible recovery action instead of a blank screen.
class PageErrorBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, message: '' };
  }

  static getDerivedStateFromError(error) {
    return {
      hasError: true,
      message: error?.message || 'This section could not be displayed.',
    };
  }

  componentDidCatch(error, info) {
    console.error('HeatLens page render failed:', error, info);
  }

  render() {
    if (this.state.hasError) {
      return (
        <section className="panel" role="alert" style={{ margin: '24px 0', padding: 24 }}>
          <div className="eyebrow">SECTION UNAVAILABLE</div>
          <h2 style={{ marginTop: 8 }}>This section could not be displayed</h2>
          <p className="body-copy">The rest of HeatLens is still available. Refresh this page to try again.</p>
          <p className="quiet-note">Details: {this.state.message}</p>
          <button className="primary-button" type="button" onClick={() => window.location.reload()}>
            Refresh HeatLens
          </button>
        </section>
      );
    }
    return this.props.children;
  }
}

function CitySearch({ currentLocation, onSelect, disabled }) {
  const [query, setQuery] = useState(currentLocation?.label || '');
  const [results, setResults] = useState([]);
  const [searching, setSearching] = useState(false);
  const [open, setOpen] = useState(false);
  const [searchError, setSearchError] = useState('');
  const [retryKey, setRetryKey] = useState(0);

  useEffect(() => {
    if (currentLocation?.label && !open) setQuery(currentLocation.label);
    // Only sync when the loaded location changes. Closing the result menu after
    // a selection must not overwrite the city that is currently being loaded.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentLocation]);

  useEffect(() => {
    const term = query.trim().replace(/\s+/g, ' ');
    if (term.length < 2 || !open) {
      setResults([]);
      setSearching(false);
      setSearchError('');
      return undefined;
    }

    const cacheKey = term.toLocaleLowerCase();
    const cached = LOCATION_SEARCH_CACHE.get(cacheKey);
    if (cached) {
      setResults(cached);
      setSearchError('');
      setSearching(false);
      return undefined;
    }

    const controller = new AbortController();
    let active = true;
    setSearching(true);
    setSearchError('');

    const timer = window.setTimeout(async () => {
      try {
        const payload = await api(`/api/locations/search?name=${encodeURIComponent(term)}`, {
          signal: controller.signal,
        });
        if (!active) return;
        const found = payload.results || [];
        if (found.length) LOCATION_SEARCH_CACHE.set(cacheKey, found);
        setResults(found);
      } catch (err) {
        if (!active || err.name === 'AbortError') return;
        setResults([]);
        setSearchError(err.message || 'City search could not reach the location service. Please try again.');
      } finally {
        if (active) setSearching(false);
      }
    }, 350);

    return () => {
      active = false;
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [query, open, retryKey]);

  const choose = (location) => {
    setQuery(location.label);
    setOpen(false);
    setResults([]);
    setSearchError('');
    onSelect(location);
  };

  const showDropdown = open && query.trim().length >= 2;

  return (
    <div className={`city-search ${searching ? 'is-searching' : ''}`}>
      <Search size={19} className="city-search-icon" />
      <input
        value={query}
        onChange={(event) => { setQuery(event.target.value); setOpen(true); }}
        onFocus={(event) => { setOpen(true); event.target.select(); }}
        onBlur={() => setOpen(false)}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && results.length) choose(results[0]);
          if (event.key === 'Escape') setOpen(false);
        }}
        placeholder="Search any city or region"
        aria-label="Search any city or region"
        autoComplete="off"
        disabled={disabled}
      />
      {searching && <span className="search-inline-status"><span className="mini-spinner" />Searching…</span>}
      {showDropdown && (
        <div className="city-results" role="listbox" aria-label="City search results">
          {searching ? (
            <div className="city-search-feedback"><span className="mini-spinner" /><span><strong>Searching cities…</strong><small>Finding matching places worldwide</small></span></div>
          ) : searchError ? (
            <div className="city-result-error"><span>{searchError}</span><button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => setRetryKey((key) => key + 1)}>Try again</button></div>
          ) : results.length ? results.map((location) => (
            <button type="button" role="option" aria-selected="false" key={location.id || `${location.latitude}-${location.longitude}`} onMouseDown={(event) => event.preventDefault()} onClick={() => choose(location)}>
              <MapPin size={17} />
              <span><strong>{location.name}</strong><small>{[location.admin1, location.country].filter(Boolean).join(', ')}</small></span>
            </button>
          )) : <div className="city-result-empty">No matching places found. Try a different spelling.</div>}
        </div>
      )}
    </div>
  );
}

function EmptyData() {
  return (
    <section className="empty-data panel">
      <div className="empty-data-icon"><MapPin size={25} /></div>
      <div className="eyebrow">GLOBAL CITY EXPLORER</div>
      <h2>Choose a city to begin</h2>
      <p>Search for a city anywhere in the world to explore its historical climate patterns and surrounding map context.</p>
      <div className="empty-data-hint">Start typing in the city search above.</div>
    </section>
  );
}

function Overview({ summary, trends, cells, location }) {
  const topCells = [...cells].sort((a, b) => b.heat_days_40c - a.heat_days_40c).slice(0, 8);
  return (
    <>
      <SectionTitle
        eyebrow={`${location?.name || 'CITY'} · CLIMATE OVERVIEW`}
        title={`Urban climate overview${location?.country ? ` · ${location.country}` : ''}`}
        subtitle={`Historical climate patterns from ${summary.period_start} to ${summary.period_end}.`}
      />
      <div className="stats-grid stats-grid-five">
        <StatCard label="Climate grid cells" value={num(summary.grid_cells, 0)} detail="Unique returned ERA5-Land cells" icon={MapIcon} tone="blue" />
        <StatCard label="Daily records" value={num(summary.daily_grid_records, 0)} detail="Grid cell × day observations" icon={Database} tone="blue" />
        <StatCard label="Mean air temperature" value={num(summary.mean_air_temp_c)} suffix="°C" detail="Daily 2 m mean temperature" icon={Activity} tone="coral" />
        <StatCard label="Mean daily maximum" value={num(summary.mean_daily_max_c)} suffix="°C" detail="Daily 2 m maximum temperature" icon={Flame} tone="amber" />
        <StatCard label="Mean relative humidity" value={num(summary.mean_relative_humidity_pct)} suffix="%" detail="Daily 2 m mean humidity" icon={Activity} tone="green" />
      </div>
      <div className="content-grid two-col overview-charts">
        <section className="panel">
          <div className="panel-heading"><div><h3>Monthly temperature trend</h3><p>Mean of daily maximum 2 m air temperature across returned grid cells</p></div><span className="mini-tag">ERA5-LAND</span></div>
          <div className="chart-box"><ResponsiveContainer width="100%" height="100%"><LineChart data={trends} margin={{ top: 10, right: 12, left: -15, bottom: 0 }}>
            <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e9edf3" />
            <XAxis dataKey="month" tick={{ fill: '#77859a', fontSize: 9 }} minTickGap={20} />
            <YAxis unit="°C" tick={{ fill: '#8895a7', fontSize: 10 }} />
            <Tooltip formatter={(value) => [`${num(value, 2)} °C`, 'Mean daily maximum']} />
            <Line type="monotone" dataKey="mean_daily_max_c" stroke="#e46a51" strokeWidth={2.2} dot={false} />
          </LineChart></ResponsiveContainer></div>
        </section>
        <section className="panel">
          <div className="panel-heading"><div><h3>Monthly relative humidity</h3><p>Mean daily 2 m relative humidity across returned grid cells</p></div><span className="mini-tag">PERCENT</span></div>
          <div className="chart-box"><ResponsiveContainer width="100%" height="100%"><BarChart data={trends} margin={{ top: 10, right: 12, left: -15, bottom: 0 }}>
            <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e9edf3" />
            <XAxis dataKey="month" tick={{ fill: '#77859a', fontSize: 9 }} minTickGap={20} />
            <YAxis tick={{ fill: '#8895a7', fontSize: 10 }} />
            <Tooltip formatter={(value) => [`${num(value, 2)}%`, 'Mean relative humidity']} />
            <Bar dataKey="mean_humidity_pct" fill="#4388bf" radius={[4, 4, 0, 0]} />
          </BarChart></ResponsiveContainer></div>
        </section>
      </div>
      <section className="panel table-panel">
        <div className="panel-heading"><div><h3>Grid cells with the most 40°C+ days</h3><p>Ranked by historical threshold-day counts across the selected grid cells</p></div><span className="mini-tag">SCREENING</span></div>
        <div className="table-wrap"><table><thead><tr><th>ERA5-Land grid cell</th><th>Latitude</th><th>Longitude</th><th>Mean daily max</th><th>Highest daily max</th><th>Days ≥ 40°C</th></tr></thead>
          <tbody>{topCells.map((cell) => <tr key={cell.grid_id}><td className="strong-cell">{cell.grid_id}</td><td>{num(cell.latitude, 3)}</td><td>{num(cell.longitude, 3)}</td><td>{num(cell.mean_daily_max_c)} °C</td><td>{num(cell.highest_daily_max_c)} °C</td><td>{num(cell.heat_days_40c, 0)}</td></tr>)}</tbody></table></div>
      </section>
    </>
  );
}

function MapViewportSync({ center }) {
  const map = useMap();
  useEffect(() => {
    map.setView(center, 10, { animate: false });
  }, [map, center[0], center[1]]);
  return null;
}

function ClimateMap({ cells, osmFeatures, location }) {
  const [metric, setMetric] = useState('mean_daily_max_c');
  const selected = useMemo(() => cells.filter((row) => Number.isFinite(Number(row.latitude)) && Number.isFinite(Number(row.longitude))), [cells]);
  const center = location
    ? [location.latitude, location.longitude]
    : selected.length
      ? [selected.reduce((sum, row) => sum + row.latitude, 0) / selected.length, selected.reduce((sum, row) => sum + row.longitude, 0) / selected.length]
      : [0, 0];
  const mapLongitude = (longitude) => {
    if (!location) return longitude;
    let adjusted = longitude;
    while (adjusted - location.longitude > 180) adjusted -= 360;
    while (adjusted - location.longitude < -180) adjusted += 360;
    return adjusted;
  };
  const valueLabel = metric === 'mean_daily_max_c' ? 'Mean daily maximum (°C)' : metric === 'highest_daily_max_c' ? 'Highest daily maximum (°C)' : 'Days with max temperature ≥40°C';
  const valueOf = (row) => Number(row[metric] || 0);
  const markerColor = (row) => metric === 'heat_days_40c' ? (valueOf(row) >= 30 ? '#e85e46' : valueOf(row) >= 10 ? '#e5a33d' : '#269d86') : tempColor(valueOf(row));
  return (
    <>
      <SectionTitle eyebrow="GEOSPATIAL EXPLORER" title="Explore climate grid cells" subtitle="Explore historical temperature patterns across the selected city’s climate grid." />
      <section className="panel map-panel">
        <div className="map-toolbar">
          <label>Map layer<select value={metric} onChange={(event) => setMetric(event.target.value)}>
            <option value="mean_daily_max_c">Mean daily maximum temperature</option>
            <option value="highest_daily_max_c">Highest daily maximum temperature</option>
            <option value="heat_days_40c">Days ≥ 40°C</option>
          </select></label>
          <div className="map-legend"><span><i className="dot lower" /> Lower</span><span><i className="dot moderate" /> Elevated</span><span><i className="dot higher" /> High</span></div>
        </div>
        <div className="map-shell">
          <MapContainer center={center} zoom={10} scrollWheelZoom className="heat-map">
            <MapViewportSync center={center} />
            <OpenFreeMapLayer />
            {selected.map((row) => (
              <CircleMarker key={row.grid_id} center={[row.latitude, mapLongitude(row.longitude)]} radius={9}
                pathOptions={{ color: markerColor(row), fillColor: markerColor(row), fillOpacity: 0.78, weight: 1.5 }}>
                <MapTooltip>
                  <strong>{row.grid_id}</strong><br />
                  Mean daily max: {num(row.mean_daily_max_c)} °C<br />
                  Highest daily max: {num(row.highest_daily_max_c)} °C<br />
                  Days ≥40°C: {num(row.heat_days_40c, 0)}<br />
                  Mean humidity: {num(row.mean_relative_humidity_pct)}%
                </MapTooltip>
              </CircleMarker>
            ))}
            {osmFeatures.map((feature) => (
              <CircleMarker key={feature.osm_id} center={[feature.latitude, mapLongitude(feature.longitude)]} radius={5}
                pathOptions={{ color: feature.category === 'healthcare' ? '#397fbc' : feature.category === 'park' ? '#249b75' : '#7956b3', fillColor: feature.category === 'healthcare' ? '#397fbc' : feature.category === 'park' ? '#249b75' : '#7956b3', fillOpacity: 0.9, weight: 1 }}>
                <MapTooltip><strong>{feature.name}</strong><br />{feature.category} · OpenStreetMap</MapTooltip>
              </CircleMarker>
            ))}
          </MapContainer>
        </div>
        <div className="map-footnote">{valueLabel} · Basemap: OpenFreeMap / OpenMapTiles / OpenStreetMap contributors.</div>
      </section>
    </>
  );
}

function SciencePage({ model }) {
  // The model request runs after the climate overview is displayed. A visitor
  // can open this page before that request finishes, so render a loading state
  // instead of dereferencing model.metrics while model is still null.
  if (!model?.metrics) {
    return (
      <>
        <SectionTitle eyebrow="CLIMATE ANALYTICS" title="Next-day temperature model" subtitle="A baseline model using recent weather patterns to estimate the next day's maximum air temperature." />
        <section className="panel">
          <div className="loading-state">
            <div className="loader" />
            <strong>Evaluating the climate model…</strong>
            <p className="body-copy">The model results will appear here when evaluation is complete.</p>
          </div>
        </section>
      </>
    );
  }

  const topFeatures = Array.isArray(model.feature_importance) ? model.feature_importance : [];
  const chartRows = [...topFeatures].reverse().map((item) => ({ ...item, short: item.feature.replaceAll('_', ' ') }));
  return (
    <>
      <SectionTitle eyebrow="CLIMATE ANALYTICS" title="Next-day temperature model" subtitle="A baseline model using recent weather patterns to estimate the next day's maximum air temperature." />
      <div className="stats-grid three-stats">
        <StatCard label="Mean absolute error" value={num(model.metrics.mae_c, 2)} suffix="°C" detail="Lower is better" icon={Activity} tone="blue" />
        <StatCard label="Root mean squared error" value={num(model.metrics.rmse_c, 2)} suffix="°C" detail="Penalises larger errors" icon={BarChart3} tone="coral" />
        <StatCard label="R² score" value={num(model.metrics.r2, 3)} detail={`${num(model.metrics.test_records, 0)} temporal holdout rows`} icon={BrainCircuit} tone="green" />
      </div>
      <div className="content-grid two-col">
        <section className="panel">
          <div className="panel-heading"><div><h3>Feature importance</h3><p>Permutation importance for the selected model, or absolute coefficient size for linear regression</p></div><span className="mini-tag">MODEL</span></div>
          <div className="chart-box tall"><ResponsiveContainer width="100%" height="100%"><BarChart data={chartRows} layout="vertical" margin={{ top: 4, right: 20, left: 12, bottom: 4 }}>
            <CartesianGrid strokeDasharray="3 3" horizontal={false} stroke="#e9edf3" />
            <XAxis type="number" tick={{ fill: '#77859a', fontSize: 10 }} />
            <YAxis type="category" dataKey="short" width={145} tick={{ fill: '#64748b', fontSize: 9 }} />
            <Tooltip formatter={(value) => [num(value, 4), 'Importance']} />
            <Bar dataKey="importance" fill="#3f83c8" radius={[0, 5, 5, 0]} />
          </BarChart></ResponsiveContainer></div>
        </section>
        <section className="panel model-notes">
          <div className="panel-heading"><div><h3>Model card</h3><p>Training and evaluation details</p></div><span className="mini-tag">TEMPORAL SPLIT</span></div>
          <div className="model-card-row"><span>Selected model</span><strong>{model.model}</strong></div>
          <div className="model-card-row"><span>Prediction target</span><strong>Next-day 2 m maximum temperature</strong></div>
          <div className="model-card-row"><span>Training rows</span><strong>{num(model.metrics.train_records, 0)}</strong></div>
          <div className="model-card-row"><span>Test rows</span><strong>{num(model.metrics.test_records, 0)}</strong></div>
          <div className="model-card-row"><span>Temporal test starts</span><strong>{model.metrics.temporal_split_date}</strong></div>
          <div className="model-card-row"><span>Naive persistence MAE</span><strong>{num(model.metrics.naive_persistence_mae_c, 2)} °C</strong></div>
        </section>
      </div>
    </>
  );
}

function PlanningPage() {
  const [threshold, setThreshold] = useState(40);
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const run = async () => {
    setBusy(true); setError('');
    try { setResult(await api(`/api/planning/heat-screen?threshold_c=${threshold}`)); }
    catch (err) { setError(err.message); }
    finally { setBusy(false); }
  };
  useEffect(() => { run(); }, []); // Run once on page entry.
  return (
    <>
      <SectionTitle eyebrow="HEAT PLANNING" title="Temperature-threshold screening" subtitle="Compare how often each model grid cell crossed a selected daily maximum air-temperature threshold." />
      <div className="content-grid two-col">
        <section className="panel planning-card">
          <div className="panel-heading"><div><h3>Choose a screening threshold</h3><p>Rank grid cells by how often daily maximum temperature exceeds your selected value.</p></div><span className="mini-tag">WHAT-IF FILTER</span></div>
          <div className="slider-heading"><span>Daily maximum temperature</span><strong>{threshold} °C</strong></div>
          <input type="range" min="35" max="45" step="1" value={threshold} onChange={(event) => setThreshold(Number(event.target.value))} />
          <button className="primary-button full-button" onClick={run} disabled={busy}>{busy ? 'Calculating…' : 'Run threshold screening'}</button>
          {error && <Notice type="error">{error}</Notice>}
          {result && <div className="scenario-result"><div><span>Threshold</span><strong>{result.threshold_c} °C</strong></div><div><span>Grid cells ranked</span><strong>{result.grid_cells.length}</strong></div><p>{result.note}</p></div>}
        </section>
        <section className="panel">
          <div className="panel-heading"><div><h3>Highest threshold-day counts</h3><p>Ranked using the selected threshold</p></div><span className="mini-tag">GRID CELLS</span></div>
          {result?.grid_cells?.length ? <div className="table-wrap"><table><thead><tr><th>Grid cell</th><th>Days</th><th>Highest max</th></tr></thead><tbody>{result.grid_cells.slice(0, 12).map((cell) => <tr key={cell.grid_id}><td className="strong-cell">{cell.grid_id}</td><td>{cell.days_at_or_above_threshold}</td><td>{num(cell.highest_daily_max_c)} °C</td></tr>)}</tbody></table></div> : <p className="body-copy">Run the screening to see the grid-cell ranking.</p>}
        </section>
      </div>
    </>
  );
}

function DataPage({ metadata, cells, osmFeatures, onLoadOsm, osmLoading }) {
  // Keep this screen resilient if an optional metadata field is absent.
  const safeMetadata = metadata && typeof metadata === 'object' ? metadata : {};
  const safeCells = Array.isArray(cells) ? cells : [];
  const safeOsmFeatures = Array.isArray(osmFeatures) ? osmFeatures : [];
  const csvUrl = `${API_BASE}/api/export/powerbi.csv`;
  const geoUrl = `${API_BASE}/api/export/geojson`;
  const location = safeMetadata.location && typeof safeMetadata.location === 'object' ? safeMetadata.location : {};
  return (
    <>
      <SectionTitle eyebrow="DATA & EXPORTS" title="Sources and downloads" subtitle="Review the selected city's source data and export the records used in the analysis." />
      <div className="content-grid two-col">
        <section className="panel">
          <div className="panel-heading"><div><h3>Climate dataset</h3><p>{location?.label || location?.name || 'Selected location'}</p></div><span className="mini-tag">ERA5-LAND</span></div>
          <div className="model-card-row"><span>Provider</span><strong>Open-Meteo</strong></div>
          <div className="model-card-row"><span>Period</span><strong>{safeMetadata.start_date || '—'} – {safeMetadata.end_date || '—'}</strong></div>
          <div className="model-card-row"><span>Grid resolution</span><strong>0.1° · approx. 11 km</strong></div>
          <div className="model-card-row"><span>Grid cells</span><strong>{safeCells.length}</strong></div>
          <p className="quiet-note">ERA5-Land represents gridded near-surface air temperature, not satellite surface temperature or a street-level reading.</p>
          <p className="source-links"><a href={safeMetadata.data_source_url || '#'} target="_blank" rel="noreferrer">Dataset documentation</a> · Data licence: {safeMetadata.license || 'Not specified'}</p>
        </section>
        <section className="panel">
          <div className="panel-heading"><div><h3>Power BI & GIS exports</h3><p>Download the selected city's current analysis dataset.</p></div><FileSpreadsheet size={21} className="heading-icon" /></div>
          <a className="export-link" href={csvUrl}><span className="export-icon"><FileSpreadsheet size={20} /></span><span><strong>Daily climate CSV</strong><small>For Power BI and spreadsheet analysis</small></span><ArrowDownToLine size={17} /></a>
          <a className="export-link" href={geoUrl}><span className="export-icon"><MapIcon size={20} /></span><span><strong>GeoJSON grid summary</strong><small>Grid-cell summaries and coordinates</small></span><ArrowDownToLine size={17} /></a>
        </section>
      </div>
      <section className="panel table-panel">
        <div className="panel-heading"><div><h3>Grid summary</h3><p>{safeCells.length} returned ERA5-Land cells</p></div><span className="mini-tag">GRID CELLS</span></div>
        <div className="table-wrap"><table><thead><tr><th>Grid ID</th><th>Latitude</th><th>Longitude</th><th>Mean air temp.</th><th>Mean daily max.</th><th>Days ≥40°C</th></tr></thead><tbody>
          {safeCells.slice(0, 15).map((row) => <tr key={row.grid_id}><td className="strong-cell">{row.grid_id}</td><td>{num(row.latitude, 3)}</td><td>{num(row.longitude, 3)}</td><td>{num(row.mean_air_temp_c)} °C</td><td>{num(row.mean_daily_max_c)} °C</td><td>{num(row.heat_days_40c, 0)}</td></tr>)}
        </tbody></table></div>
      </section>
      <section className="panel osm-panel">
        <div className="panel-heading"><div><h3>OpenStreetMap context</h3><p>Mapped parks, localities and healthcare locations</p></div><Layers3 size={21} className="heading-icon" /></div>
        <div className="osm-status-row"><strong>{safeOsmFeatures.length.toLocaleString()} mapped features</strong><button className="secondary-button" onClick={onLoadOsm} disabled={osmLoading}>{osmLoading ? 'Loading…' : 'Refresh map context'}</button></div>
        <p className="source-links">© OpenStreetMap contributors · Open Database License (ODbL). Coverage varies by location.</p>
      </section>
    </>
  );
}

export default function App() {
  const [activePage, setActivePage] = useState('overview');
  const [metadata, setMetadata] = useState(null);
  const [summary, setSummary] = useState(null);
  const [cells, setCells] = useState([]);
  const [trends, setTrends] = useState([]);
  const [model, setModel] = useState(null);
  const [osmFeatures, setOsmFeatures] = useState([]);
  const [selectedLocation, setSelectedLocation] = useState(null);
  const [loading, setLoading] = useState(true);
  const [ingesting, setIngesting] = useState(false);
  const [loadingLocationName, setLoadingLocationName] = useState('');
  const ingestLockRef = useRef(false);
  const refreshSequenceRef = useRef(0);
  const [osmLoading, setOsmLoading] = useState(false);
  const [error, setError] = useState('');
  const [lastUpdated, setLastUpdated] = useState(new Date());

  const refresh = useCallback(async ({ showLoading = true } = {}) => {
    const sequence = ++refreshSequenceRef.current;
    if (showLoading) setLoading(true);
    setError('');
    try {
      const [meta, osm] = await Promise.all([
        api('/api/metadata'),
        api('/api/osm/features'),
      ]);
      if (sequence !== refreshSequenceRef.current) return;
      setMetadata(meta);
      setSelectedLocation(meta.location || null);
      setOsmFeatures(osm);

      if (!meta.data_loaded) {
        setSummary(null); setCells([]); setTrends([]); setModel(null);
        return;
      }

      const [nextSummary, nextCells, nextTrends] = await Promise.all([
        api('/api/summary'), api('/api/grid-cells'), api('/api/trends'),
      ]);
      if (sequence !== refreshSequenceRef.current) return;
      setSummary(nextSummary);
      setCells(nextCells);
      setTrends(nextTrends);
      setModel(null);
      setLastUpdated(new Date());

      // The model fit is the slowest optional dashboard request. Do not make
      // the user wait for it before showing the new city's climate overview.
      if (showLoading) setLoading(false);
      api('/api/model/metrics')
        .then((nextModel) => {
          if (sequence === refreshSequenceRef.current) setModel(nextModel);
        })
        .catch((modelError) => {
          if (sequence === refreshSequenceRef.current) setModel({ error: modelError.message });
        });
    } catch (err) {
      if (sequence === refreshSequenceRef.current) setError(err.message);
    } finally {
      if (showLoading && sequence === refreshSequenceRef.current) setLoading(false);
    }
  }, []);

  useEffect(() => { refresh(); }, [refresh]);

  const loadLocation = async (location) => {
    if (ingestLockRef.current) return;
    ingestLockRef.current = true;
    const cityName = location.name || location.label;
    setIngesting(true);
    setLoadingLocationName(cityName);
    setError('');
    try {
      await api('/api/ingest/location', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: location.label || location.name,
          latitude: location.latitude,
          longitude: location.longitude,
          timezone: location.timezone || 'auto',
          start_date: '2023-01-01',
          end_date: '2025-12-31',
        }),
      });
      setActivePage('overview');
      await refresh({ showLoading: false });
    } catch (err) {
      const reason = err.message?.trim() || 'The climate data service did not respond. Please try again.';
      setError(`Could not load climate data for ${cityName}. ${reason}`);
    } finally {
      ingestLockRef.current = false;
      setIngesting(false);
      setLoadingLocationName('');
    }
  };

  const loadOsm = async () => {
    if (!metadata?.study_bbox) return;
    setOsmLoading(true);
    setError('');
    try {
      await api('/api/ingest/osm', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(metadata.study_bbox),
      });
      await refresh({ showLoading: false });
    } catch (err) {
      setError(`Could not load map context. ${err.message}`);
    } finally {
      setOsmLoading(false);
    }
  };

  const active = navItems.find((item) => item.id === activePage);
  const dataLoaded = Boolean(metadata?.data_loaded && summary);

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand"><div className="brand-mark"><Flame size={20} /></div><div><strong>HeatLens</strong><span>URBAN INTELLIGENCE</span></div></div>
        <div className="workspace-label">WORKSPACE</div>
        <nav>{navItems.map(({ id, label, icon: Icon }) => <button key={id} className={`nav-item ${activePage === id ? 'active' : ''}`} onClick={() => setActivePage(id)}><Icon size={17} /><span>{label}</span>{activePage === id && <ChevronRight size={15} className="nav-chevron" />}</button>)}</nav>
        <div className="sidebar-bottom"><div className="cloud-status"><span className={`status-indicator ${dataLoaded ? '' : 'idle'}`} /><div><strong>{dataLoaded ? selectedLocation?.name || 'Climate data loaded' : 'Select a city'}</strong><small>{dataLoaded ? 'Historical climate data' : 'Search to begin analysis'}</small></div></div><div className="sidebar-foot">GLOBAL CLIMATE EXPLORER</div></div>
      </aside>
      <main className="main-content">
        <header className="topbar">
          <div className="breadcrumb">HeatLens <span>/</span> {active?.label}</div>
          <div className="topbar-right">
            <CitySearch currentLocation={selectedLocation} onSelect={loadLocation} disabled={ingesting} />
            {dataLoaded && <button className="icon-button refresh-button" onClick={refresh} title="Refresh data"><RefreshCw size={16} /></button>}
            <div className="avatar">HL</div>
          </div>
        </header>
        {ingesting && (
          <div className="city-load-banner" role="status" aria-live="polite">
            <span className="large-spinner" />
            <span><strong>Loading climate data for {loadingLocationName}…</strong><small>Fetching historical climate records and updating the dashboard. This can take a little while.</small></span>
          </div>
        )}
        <div className="page-content">
          {error && <Notice type="error">{error}</Notice>}
          <PageErrorBoundary key={activePage}>
            {loading ? <div className="loading-state"><div className="loader" /><strong>Loading HeatLens…</strong></div> : !dataLoaded ? <EmptyData /> : <>
              {activePage === 'overview' && <Overview summary={summary} trends={trends} cells={cells} location={metadata.location} />}
              {activePage === 'map' && <ClimateMap cells={cells} osmFeatures={osmFeatures} location={metadata.location} />}
              {activePage === 'science' && (model?.error ? <Notice type="error">Model evaluation unavailable: {model.error}</Notice> : <SciencePage model={model} />)}
              {activePage === 'planning' && <PlanningPage />}
              {activePage === 'data' && <DataPage metadata={metadata} cells={cells} osmFeatures={osmFeatures} onLoadOsm={loadOsm} osmLoading={osmLoading} />}
            </>}
          </PageErrorBoundary>
          <footer className="page-footer"><span>HeatLens · Global urban climate exploration</span><span>Open-Meteo ERA5-Land · OpenStreetMap</span></footer>
        </div>
      </main>
    </div>
  );
}
