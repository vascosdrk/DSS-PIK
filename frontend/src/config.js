/**
 * CEWS Frontend Configuration
 * Supports:
 * 1. Explicit VITE_API_BASE_URL from environment (ignored if it points to 127.0.0.1/localhost while browser is on a LAN IP)
 * 2. Vite dev server (port 5173) -> http://<hostname>:8000
 * 3. Production / LAN Server (:8000) / HTTPS Reverse Proxy -> same-origin ('')
 */
const resolveApiBaseUrl = () => {
  const envUrl = (import.meta.env.VITE_API_BASE_URL || '').trim().replace(/\/+$/, '');
  if (typeof window !== 'undefined' && window.location) {
    const host = window.location.hostname;
    const isLocalBrowser = host === 'localhost' || host === '127.0.0.1';
    const envIsLocalOnly = envUrl.includes('127.0.0.1') || envUrl.includes('localhost');

    if (envUrl && !(envIsLocalOnly && !isLocalBrowser)) {
      return envUrl;
    }
    if (window.location.port === '5173') {
      return `http://${host}:8000`;
    }
    return '';
  }
  return envUrl || 'http://127.0.0.1:8000';
};

export const API_BASE_URL = resolveApiBaseUrl();

/**
 * Single Source of Truth for DSS-PIK Institutional Identity (Frontend)
 */
export const INSTITUTION_NAME =
  'BMKG Stasiun Meteorologi Kelas II Raja Haji Fisabilillah Tanjungpinang';
export const INSTITUTION_SHORT_NAME =
  'Stasiun Meteorologi Kelas II Raja Haji Fisabilillah Tanjungpinang';

export const TOKEN_STORAGE_KEY = 'dss_pik_auth_token';

export function getStoredAuthToken() {
  if (typeof window === 'undefined') return null;
  return sessionStorage.getItem(TOKEN_STORAGE_KEY) || localStorage.getItem(TOKEN_STORAGE_KEY);
}

export function setStoredAuthToken(token) {
  if (typeof window === 'undefined') return;
  if (token) {
    sessionStorage.setItem(TOKEN_STORAGE_KEY, token);
  } else {
    sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    localStorage.removeItem(TOKEN_STORAGE_KEY);
  }
}

export function getAuthHeaders(headers = {}) {
  const merged = { ...headers };
  const token = getStoredAuthToken();
  if (token) {
    merged['Authorization'] = `Bearer ${token}`;
  }
  return merged;
}

/**
 * Standardized fetch wrapper providing:
 * 1. credentials: 'include' (for signed HttpOnly cookies)
 * 2. Authorization: Bearer <token> (for cross-site / cookie-fallback resilience)
 */
export async function authFetch(url, options = {}) {
  const finalOptions = {
    ...options,
    credentials: 'include',
    headers: getAuthHeaders(options.headers || {}),
  };
  return fetch(url, finalOptions);
}

export const API_ENDPOINTS = {
  HEALTH: `${API_BASE_URL}/health`,
  SYSTEM_TIME: `${API_BASE_URL}/api/v1/system/time`,
  LOGIN: `${API_BASE_URL}/api/v1/auth/login`,
  LOGOUT: `${API_BASE_URL}/api/v1/auth/logout`,
  AUTH_ME: `${API_BASE_URL}/api/v1/auth/me`,
  PERIODS: `${API_BASE_URL}/api/v1/periods`,
  CURRENT_WARNING: (periodId, pdchtResolution) => {
    const q = new URLSearchParams();
    if (periodId) q.append('period_id', periodId);
    if (pdchtResolution) q.append('pdcht_resolution', pdchtResolution);
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/current-warning${qs ? `?${qs}` : ''}`;
  },
  HTH_TABLE: (periodId, pdchtResolution) => {
    const q = new URLSearchParams();
    if (periodId) q.append('period_id', periodId);
    if (pdchtResolution) q.append('pdcht_resolution', pdchtResolution);
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/hth${qs ? `?${qs}` : ''}`;
  },
  EARLY_WARNING_TABLE: (periodId, pdchtResolution) => {
    const q = new URLSearchParams();
    if (periodId) q.append('period_id', periodId);
    if (pdchtResolution) q.append('pdcht_resolution', pdchtResolution);
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/early-warning-table${qs ? `?${qs}` : ''}`;
  },
  STATION_DETAIL: (stationId, periodId, pdchtResolution) => {
    const q = new URLSearchParams();
    if (periodId) q.append('period_id', periodId);
    if (pdchtResolution) q.append('pdcht_resolution', pdchtResolution);
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/stations/${encodeURIComponent(stationId)}/detail${qs ? `?${qs}` : ''}`;
  },
  STATION_HISTORY: (stationId) =>
    `${API_BASE_URL}/api/v1/stations/${encodeURIComponent(stationId)}/history`,
  STATION_EVALUATION: (stationId, periodId) =>
    `${API_BASE_URL}/api/v1/stations/${encodeURIComponent(stationId)}/evaluation${periodId ? `?period_id=${encodeURIComponent(periodId)}` : ''}`,
  STATION_RAINFALL_HISTORY: (stationId, periodId, params = {}) => {
    const q = new URLSearchParams();
    if (periodId) q.append('period_id', periodId);
    if (params.days) q.append('days', params.days);
    if (params.start_date) q.append('start_date', params.start_date);
    if (params.end_date) q.append('end_date', params.end_date);
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/stations/${encodeURIComponent(stationId)}/rainfall-history${qs ? `?${qs}` : ''}`;
  },
  RAINFALL_COLUMNS: `${API_BASE_URL}/api/v1/rainfall/columns`,
  RAINFALL_DAILY_TABLE: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') {
        q.append(k, v);
      }
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/rainfall/daily-table${qs ? `?${qs}` : ''}`;
  },
  STATIONS_MASTER: `${API_BASE_URL}/api/v1/stations/master`,
  RAINFALL_INPUT_STATIONS: `${API_BASE_URL}/api/v1/stations/master`,
  RAINFALL_INPUT_CURRENT_VALUES: (startDate, endDate) =>
    `${API_BASE_URL}/api/v1/rainfall/input/current-values?start_date=${encodeURIComponent(startDate)}&end_date=${encodeURIComponent(endDate)}`,
  RAINFALL_INPUT_PREVIEW: `${API_BASE_URL}/api/v1/rainfall/input/validate-preview`,
  RAINFALL_INPUT_COMMIT: `${API_BASE_URL}/api/v1/rainfall/input/commit`,

  // DSS-PIK Data Center & Download Endpoints
  EXPORT_AVAILABILITY: `${API_BASE_URL}/api/v1/export/availability`,
  EXPORT_PREVIEW: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v);
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/export/preview${qs ? `?${qs}` : ''}`;
  },
  STATION_INFO: (stationId) =>
    `${API_BASE_URL}/api/v1/stations/${encodeURIComponent(stationId)}/info`,
  SPI_DATA: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v);
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/spi/data${qs ? `?${qs}` : ''}`;
  },
  SPI_FORECAST: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v);
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/spi/forecast${qs ? `?${qs}` : ''}`;
  },
  SPI_DOWNLOAD: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v);
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/spi/download${qs ? `?${qs}` : ''}`;
  },
  PROBABILITY_PERIODS: `${API_BASE_URL}/api/v1/probability/periods`,
  PROBABILITY_DATA: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v);
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/probability/data${qs ? `?${qs}` : ''}`;
  },
  PROBABILITY_DOWNLOAD: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v);
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/probability/download${qs ? `?${qs}` : ''}`;
  },
  RAINFALL_DOWNLOAD: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v);
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/rainfall/download${qs ? `?${qs}` : ''}`;
  },

  // Operational Warnings Refresh & Evaluate
  WARNINGS_REFRESH_EVALUATE: (periodId) => `${API_BASE_URL}/api/v1/warnings/refresh-evaluate${periodId ? `?period_id=${encodeURIComponent(periodId)}` : ''}`,

  // Operational Period Readiness & Map Generation
  PERIOD_SELECT: `${API_BASE_URL}/api/v1/periods/select`,
  PERIOD_READINESS: (periodId) => `${API_BASE_URL}/api/v1/periods/readiness${periodId ? `?period_id=${encodeURIComponent(periodId)}` : ''}`,
  MAP_GENERATE: `${API_BASE_URL}/api/v1/maps/generate`,
  MAP_GENERATE_JSON: `${API_BASE_URL}/api/v1/maps/generate-json`,
  MAP_DOWNLOAD: (filename) => `${API_BASE_URL}/api/v1/maps/download/${encodeURIComponent(filename)}`,
  MAP_HISTORY: `${API_BASE_URL}/api/v1/maps/history`,
  GEO_LAYER: (layerName) => `${API_BASE_URL}/api/v1/geo/layers/${encodeURIComponent(layerName)}`,
  GEO_ZOM_ANALYSIS: (periodId) => `${API_BASE_URL}/api/v1/geo/zom-analysis${periodId ? `?period_id=${encodeURIComponent(periodId)}` : ''}`,

  // SPI Generator Endpoints (Async Job Queue + Legacy Sync)
  SPI_GENERATOR_OPTIONS: `${API_BASE_URL}/api/v1/spi/generator/options`,
  SPI_GENERATOR_PREVIEW: `${API_BASE_URL}/api/v1/spi/generator/preview`,
  SPI_GENERATOR_EXECUTE: `${API_BASE_URL}/api/v1/spi/generator/execute`,
  SPI_GENERATOR_COMMIT: `${API_BASE_URL}/api/v1/spi/generator/commit`,
  SPI_GENERATOR_JOBS: `${API_BASE_URL}/api/v1/spi/generator/jobs`,
  SPI_GENERATOR_JOB_STATUS: (jobId) =>
    `${API_BASE_URL}/api/v1/spi/generator/jobs/${encodeURIComponent(jobId)}`,
  SPI_GENERATOR_JOB_CANCEL: (jobId) =>
    `${API_BASE_URL}/api/v1/spi/generator/jobs/${encodeURIComponent(jobId)}/cancel`,
  SPI_GENERATOR_JOB_RETRY: (jobId) =>
    `${API_BASE_URL}/api/v1/spi/generator/jobs/${encodeURIComponent(jobId)}/retry`,

  // Operational Ingestion & Multi-Scale SPI Trend
  STATION_SPI_TREND: (stationId, months = 12) =>
    `${API_BASE_URL}/api/v1/stations/${encodeURIComponent(stationId)}/spi-trend?months=${months}`,
  INGESTION_PREVIEW: `${API_BASE_URL}/api/v1/ingestion/preview`,
  INGESTION_COMMIT: `${API_BASE_URL}/api/v1/ingestion/commit`,
  INGESTION_HISTORY: (limit = 20) =>
    `${API_BASE_URL}/api/v1/ingestion/history?limit=${limit}`,
  INGESTION_LATEST_STATUS: `${API_BASE_URL}/api/v1/ingestion/latest-status`,
  INGESTION_OPERATIONAL_SUMMARY: `${API_BASE_URL}/api/v1/ingestion/operational-summary`,
  INGESTION_BATCHES: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v);
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/ingestion/batches${qs ? `?${qs}` : ''}`;
  },
  INGESTION_BATCH_DETAIL: (batchId) =>
    `${API_BASE_URL}/api/v1/ingestion/batch/${encodeURIComponent(batchId)}`,
  INGESTION_BATCH_CANCEL: (batchId) =>
    `${API_BASE_URL}/api/v1/ingestion/batch/${encodeURIComponent(batchId)}/cancel`,
  INGESTION_RECORD_CORRECT: `${API_BASE_URL}/api/v1/ingestion/record/correct`,
  INGESTION_RECORD_VOID: `${API_BASE_URL}/api/v1/ingestion/record/void`,
  INGESTION_SPI_VOID: `${API_BASE_URL}/api/v1/ingestion/spi/void`,
  INGESTION_PROBABILITY_VOID: `${API_BASE_URL}/api/v1/ingestion/probability/void`,
  INGESTION_CORRECTIONS_LOG: (limit = 100) =>
    `${API_BASE_URL}/api/v1/ingestion/corrections-log?limit=${limit}`,
  FORECAST_VINTAGES: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v);
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/forecast/vintages${qs ? `?${qs}` : ''}`;
  },
  FORECAST_VINTAGE_CATALOG: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v);
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/forecast/vintage-catalog${qs ? `?${qs}` : ''}`;
  },
  FORECAST_UPLOAD_MAT: `${API_BASE_URL}/api/v1/forecast/upload-mat`,
  FORECAST_KECAMATAN: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v);
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/forecast/kecamatan${qs ? `?${qs}` : ''}`;
  },

  // ECMWF Deterministic (ENSMEAN) Multi-Vintage Endpoints (Phase 3/4)
  DETERMINISTIC_PERIODS: `${API_BASE_URL}/api/v1/forecast/deterministic/periods`,
  DETERMINISTIC_DATA: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v);
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/forecast/deterministic/data${qs ? `?${qs}` : ''}`;
  },
  DETERMINISTIC_VINTAGES: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v);
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/forecast/deterministic/vintages${qs ? `?${qs}` : ''}`;
  },
  DETERMINISTIC_VINTAGE_DETAIL: (issueDate, params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v);
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/forecast/deterministic/vintages/${encodeURIComponent(issueDate)}${qs ? `?${qs}` : ''}`;
  },
  DETERMINISTIC_COMPLETENESS: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v);
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/forecast/deterministic/completeness${qs ? `?${qs}` : ''}`;
  },
  DETERMINISTIC_HISTORY: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v);
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/forecast/deterministic/history${qs ? `?${qs}` : ''}`;
  },
  DETERMINISTIC_DOWNLOAD: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v);
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/forecast/deterministic/download${qs ? `?${qs}` : ''}`;
  },
  INGESTION_DETERMINISTIC_VOID: `${API_BASE_URL}/api/v1/ingestion/deterministic/void`,
  INGESTION_DETERMINISTIC_REACTIVATE: `${API_BASE_URL}/api/v1/ingestion/deterministic/reactivate`,

  // Regional Warning Management & SIH3 Publication Endpoints
  REGIONAL_WARNINGS_MAPPING: `${API_BASE_URL}/api/v1/warnings/regional/mapping`,
  REGIONAL_WARNINGS_RECOMMENDATIONS: (periodId, minCoveragePct = 50.0, pdchtResolution = 'DASARIAN') => {
    const q = new URLSearchParams();
    if (periodId) q.append('period_id', periodId);
    if (minCoveragePct !== undefined && minCoveragePct !== null) q.append('min_coverage_pct', minCoveragePct);
    if (pdchtResolution) q.append('pdcht_resolution', pdchtResolution);
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/warnings/regional/recommendations${qs ? `?${qs}` : ''}`;
  },
  KECAMATAN_WARNINGS_RECOMMENDATIONS: (periodId, minCoveragePct = 50.0, pdchtResolution = 'DASARIAN') => {
    const q = new URLSearchParams();
    if (periodId) q.append('period_id', periodId);
    if (minCoveragePct !== undefined && minCoveragePct !== null) q.append('min_coverage_pct', minCoveragePct);
    if (pdchtResolution) q.append('pdcht_resolution', pdchtResolution);
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/warnings/kecamatan/recommendations${qs ? `?${qs}` : ''}`;
  },
  REGIONAL_WARNINGS_DECISIONS: (periodId, regionCode) => {
    const q = new URLSearchParams();
    if (periodId) q.append('period_id', periodId);
    if (regionCode) q.append('region_code', regionCode);
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/warnings/regional/decisions${qs ? `?${qs}` : ''}`;
  },
  REGIONAL_WARNING_DETAIL: (regionCode, periodId) => {
    const q = new URLSearchParams();
    if (periodId) q.append('period_id', periodId);
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/warnings/regional/${encodeURIComponent(regionCode)}${qs ? `?${qs}` : ''}`;
  },
  REGIONAL_WARNING_DECISION_SAVE: `${API_BASE_URL}/api/v1/warnings/regional/decision`,
  REGIONAL_WARNINGS_BULK_INIT: `${API_BASE_URL}/api/v1/warnings/regional/decisions/bulk-init`,
  SIH3_PUBLICATION_PREVIEW: `${API_BASE_URL}/api/v1/publications/sih3/preview`,
  SIH3_WEBGIS_GEOJSON: (periodId, hazardType = 'PDCHT') => {
    const q = new URLSearchParams();
    if (periodId) q.append('period_id', periodId);
    if (hazardType) q.append('hazard_type', hazardType);
    return `${API_BASE_URL}/api/v1/publications/sih3/geojson?${q.toString()}`;
  },
  FORECASTER_SNAPSHOT_SAVE: `${API_BASE_URL}/api/v1/forecaster/snapshots`,
  FORECASTER_SNAPSHOT_GET: (periodId, hazardType = 'PDCHT', versionNumber = null) => {
    const q = new URLSearchParams();
    if (hazardType) q.append('hazard_type', hazardType);
    if (versionNumber) q.append('version_number', versionNumber);
    return `${API_BASE_URL}/api/v1/forecaster/snapshots/${encodeURIComponent(periodId)}?${q.toString()}`;
  },
  FORECASTER_SNAPSHOT_HISTORY: (periodId, hazardType = 'PDCHT') =>
    `${API_BASE_URL}/api/v1/forecaster/snapshots/${encodeURIComponent(periodId)}/history?hazard_type=${encodeURIComponent(hazardType)}`,
  // Decoupled Generator Output (JPG / JSON), Explicit Save & Historical Warning Map Endpoints
  GENERATOR_OUTPUT_GENERATE_JPG: `${API_BASE_URL}/api/v1/generator-output/generate-jpg`,
  GENERATOR_OUTPUT_STAGING_JPG: (generationId) =>
    `${API_BASE_URL}/api/v1/generator-output/staging/${encodeURIComponent(generationId)}/jpg`,
  GENERATOR_OUTPUT_GENERATE_JSON: `${API_BASE_URL}/api/v1/generator-output/generate-json`,
  GENERATOR_OUTPUT_GENERATE_TABLE: `${API_BASE_URL}/api/v1/generator-output/generate-table`,
  GENERATOR_OUTPUT_SAVE: `${API_BASE_URL}/api/v1/generator-output/save`,
  GENERATOR_OUTPUT_HISTORICAL_MAP: (periodId) =>
    `${API_BASE_URL}/api/v1/generator-output/historical-map/${encodeURIComponent(periodId)}`,
  GENERATOR_OUTPUT_ARCHIVE_DOWNLOAD: (archiveId, artifactType) =>
    `${API_BASE_URL}/api/v1/generator-output/archives/${encodeURIComponent(archiveId)}/download/${encodeURIComponent(artifactType)}`,
  SIH3_PUBLICATION_VALIDATE: `${API_BASE_URL}/api/v1/publications/sih3/validate`,
  SIH3_PUBLICATION_WORKFLOW: `${API_BASE_URL}/api/v1/publications/sih3/workflow`,
  SIH3_PUBLICATION_PUBLISH: `${API_BASE_URL}/api/v1/publications/sih3/publish`,
  SIH3_PUBLICATION_HISTORY: (periodId, limit = 50) => {
    const q = new URLSearchParams();
    if (periodId) q.append('period_id', periodId);
    if (limit) q.append('limit', limit);
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/publications/sih3/history${qs ? `?${qs}` : ''}`;
  },
  SIH3_PUBLICATION_LATEST_JSON: (periodId) => {
    const q = new URLSearchParams();
    if (periodId) q.append('period_id', periodId);
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/publications/sih3/latest.json${qs ? `?${qs}` : ''}`;
  },
  SIH3_PUBLICATION_JSON_BY_ID: (publicationId) =>
    `${API_BASE_URL}/api/v1/publications/sih3/${encodeURIComponent(publicationId)}/json`,

  // Rainfall Input Module V2 (Auto Template Detection, Multi-Format & Manual)
  RAINFALL_V2_REGENCIES: `${API_BASE_URL}/api/v1/rainfall/v2/regencies`,
  RAINFALL_V2_DETECT: `${API_BASE_URL}/api/v1/rainfall/v2/detect`,
  RAINFALL_V2_PROFILES: `${API_BASE_URL}/api/v1/rainfall/v2/profiles`,
  RAINFALL_V2_PREVIEW: `${API_BASE_URL}/api/v1/rainfall/v2/preview`,
  RAINFALL_V2_COMMIT: `${API_BASE_URL}/api/v1/rainfall/v2/commit`,
  RAINFALL_V2_MANUAL_PREVIEW: `${API_BASE_URL}/api/v1/rainfall/v2/manual/preview`,
  RAINFALL_V2_MANUAL_COMMIT: `${API_BASE_URL}/api/v1/rainfall/v2/manual/commit`,
  RAINFALL_V2_DELETE_PREVIEW: `${API_BASE_URL}/api/v1/rainfall/v2/delete/preview`,
  RAINFALL_V2_DELETE_COMMIT: `${API_BASE_URL}/api/v1/rainfall/v2/delete/commit`,
  RAINFALL_V2_RECORDS: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v);
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/rainfall/v2/records${qs ? `?${qs}` : ''}`;
  },
  RAINFALL_V2_RECORD_CORRECT: `${API_BASE_URL}/api/v1/rainfall/v2/records/correct`,
  RAINFALL_V2_RECORDS_VOID_SELECTED: `${API_BASE_URL}/api/v1/rainfall/v2/records/void-selected`,
  RAINFALL_V2_VOID_BATCH_RECOVER: (batchId) =>
    `${API_BASE_URL}/api/v1/rainfall/v2/void-batches/${encodeURIComponent(batchId)}/recover`,

  // Sprint 1: SOP Harian/Dasarian, Sifat Hujan (ASH/PSH) & Verifikasi Prakiraan (CH/SH)
  SOP_KARTU_HUJAN: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v);
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/v1/sop/kartu-hujan${qs ? `?${qs}` : ''}`;
  },
  SOP_KARTU_HUJAN_SAVE: `${API_BASE_URL}/api/v1/sop/kartu-hujan`,
  SOP_DAILY_SUMMARY: (dateStr) =>
    `${API_BASE_URL}/api/v1/sop/daily-summary${dateStr ? `?date=${encodeURIComponent(dateStr)}` : ''}`,
  SOP_DASARIAN_COMPLETENESS: (year, month, dasarian) =>
    `${API_BASE_URL}/api/v1/sop/dasarian-completeness?year=${encodeURIComponent(year)}&month=${encodeURIComponent(month)}&dasarian=${encodeURIComponent(dasarian)}`,
  SOP_EXPORT_POS_HUJAN_BINTAN: (year, month, dasarian) => {
    const q = new URLSearchParams({ year, month });
    if (dasarian) q.append('dasarian', dasarian);
    return `${API_BASE_URL}/api/v1/sop/export/pos-hujan-bintan?${q.toString()}`;
  },
  SOP_EXPORT_HTH_PUSAT: (year, month, dasarian) =>
    `${API_BASE_URL}/api/v1/sop/export/hth-pusat?year=${encodeURIComponent(year)}&month=${encodeURIComponent(month)}&dasarian=${encodeURIComponent(dasarian)}`,
  SOP_SIFAT_HUJAN: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v);
    });
    return `${API_BASE_URL}/api/v1/sop/sifat-hujan?${q.toString()}`;
  },
  SOP_EXPORT_SIFAT_HUJAN: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v);
    });
    return `${API_BASE_URL}/api/v1/sop/export/sifat-hujan?${q.toString()}`;
  },
  VERIFICATION_SUMMARY: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v);
    });
    return `${API_BASE_URL}/api/v1/verification/summary?${q.toString()}`;
  },
  VERIFICATION_ANNUAL: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v);
    });
    return `${API_BASE_URL}/api/v1/verification/annual?${q.toString()}`;
  },
  VERIFICATION_EXPORT: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v);
    });
    return `${API_BASE_URL}/api/v1/verification/export?${q.toString()}`;
  },

  // Sprint 2: Pure-Python Automated Cartography & 8-Bit GeoTIFF Mapping
  GIS_MAPS_CATALOG: `${API_BASE_URL}/api/v1/gis-maps/catalog`,
  GIS_MAPS_GENERATE: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v);
    });
    return `${API_BASE_URL}/api/v1/gis-maps/generate?${q.toString()}`;
  },
  GIS_MAPS_BATCH_DOWNLOAD: `${API_BASE_URL}/api/gis/batch-download`,

  // Sprint 2.13: Automated & On-Demand System Backups
  SYSTEM_BACKUPS: `${API_BASE_URL}/api/system/backups`,
  SYSTEM_BACKUPS_CREATE: `${API_BASE_URL}/api/system/backups/create`,
  SYSTEM_BACKUP_DOWNLOAD: (filename) =>
    `${API_BASE_URL}/api/system/backups/${encodeURIComponent(filename)}/download`,

  // Sprint 2.14: Inline Forecast Adjustments & Read-Only External API Key Management
  FORECAST_ADJUST_DETERMINISTIC: `${API_BASE_URL}/api/forecasts/adjust/deterministic`,
  FORECAST_ADJUST_PROBABILITY: `${API_BASE_URL}/api/forecasts/adjust/probability`,
  FORECAST_ADJUST_RESET: (forecastType, params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null) q.append(k, v);
    });
    return `${API_BASE_URL}/api/forecasts/adjust/${encodeURIComponent(forecastType)}?${q.toString()}`;
  },
  SYSTEM_EXTERNAL_API_KEYS: `${API_BASE_URL}/api/system/external-api-keys`,
  SYSTEM_EXTERNAL_API_KEY_REVOKE: (keyId) =>
    `${API_BASE_URL}/api/system/external-api-keys/${encodeURIComponent(keyId)}`,

  // Sprint 3.1: Operational Logbook, Monthly Duty Schedule & Timeliness Scoring
  LOGBOOK_META: `${API_BASE_URL}/api/logbook/meta`,
  LOGBOOK_MATRIX: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, String(v));
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/logbook/matrix${qs ? `?${qs}` : ''}`;
  },
  LOGBOOK_ENTRIES: `${API_BASE_URL}/api/logbook/entries`,
  LOGBOOK_ENTRIES_BULK: `${API_BASE_URL}/api/logbook/entries/bulk`,
  LOGBOOK_ENTRY_DELETE: (entryId) =>
    `${API_BASE_URL}/api/logbook/entries/${encodeURIComponent(entryId)}`,
  LOGBOOK_ENTRY_PARAF: (entryId) =>
    `${API_BASE_URL}/api/logbook/entries/${encodeURIComponent(entryId)}/paraf`,
  LOGBOOK_ENTRIES_PARAF_BATCH: `${API_BASE_URL}/api/logbook/entries/paraf-batch`,
  LOGBOOK_SCHEDULE: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, String(v));
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/logbook/schedule${qs ? `?${qs}` : ''}`;
  },
  LOGBOOK_SCHEDULE_CELL: `${API_BASE_URL}/api/logbook/schedule/cell`,
  LOGBOOK_SCHEDULE_BULK: `${API_BASE_URL}/api/logbook/schedule/bulk`,

  // Sprint 3.2 (Phase 2): Summary Analytics, Additional Activities, 2027 Trackers, SKP & Excel Export
  LOGBOOK_DASHBOARD: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, String(v));
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/logbook/dashboard${qs ? `?${qs}` : ''}`;
  },
  LOGBOOK_DATA_SERVICES: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, String(v));
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/logbook/data-services${qs ? `?${qs}` : ''}`;
  },
  LOGBOOK_DATA_SERVICE_ITEM: (id) => `${API_BASE_URL}/api/logbook/data-services/${encodeURIComponent(id)}`,
  LOGBOOK_DATA_SERVICE_PARAF: (id) => `${API_BASE_URL}/api/logbook/data-services/${encodeURIComponent(id)}/paraf`,
  LOGBOOK_EXTERNAL_ACTIVITIES: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, String(v));
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/logbook/external-activities${qs ? `?${qs}` : ''}`;
  },
  LOGBOOK_EXTERNAL_ACTIVITY_ITEM: (id) => `${API_BASE_URL}/api/logbook/external-activities/${encodeURIComponent(id)}`,
  LOGBOOK_EXTERNAL_ACTIVITY_PARAF: (id) => `${API_BASE_URL}/api/logbook/external-activities/${encodeURIComponent(id)}/paraf`,
  LOGBOOK_INSPECTIONS: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, String(v));
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/logbook/inspections${qs ? `?${qs}` : ''}`;
  },
  LOGBOOK_INSPECTION_ITEM: (id) => `${API_BASE_URL}/api/logbook/inspections/${encodeURIComponent(id)}`,
  LOGBOOK_INSPECTION_PARAF: (id) => `${API_BASE_URL}/api/logbook/inspections/${encodeURIComponent(id)}/paraf`,
  LOGBOOK_BULLETINS: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, String(v));
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/logbook/bulletins${qs ? `?${qs}` : ''}`;
  },
  LOGBOOK_BULLETIN_ITEM: (id) => `${API_BASE_URL}/api/logbook/bulletins/${encodeURIComponent(id)}`,
  LOGBOOK_BULLETIN_SYNC: (id) => `${API_BASE_URL}/api/logbook/bulletins/${encodeURIComponent(id)}/sync-matrix`,
  LOGBOOK_DSSPIK_SUGGESTIONS: (dateStr) =>
    `${API_BASE_URL}/api/logbook/dsspik-suggestions${dateStr ? `?date=${encodeURIComponent(dateStr)}` : ''}`,
  LOGBOOK_SKP: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, String(v));
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/logbook/skp${qs ? `?${qs}` : ''}`;
  },
  LOGBOOK_EXPORT_EXCEL: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, String(v));
    });
    const qs = q.toString();
    return `${API_BASE_URL}/api/logbook/export-excel${qs ? `?${qs}` : ''}`;
  },
};

