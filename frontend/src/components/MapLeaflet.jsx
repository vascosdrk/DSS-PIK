import React, { useEffect, useRef, useState, useMemo, useCallback } from 'react';
import L from 'leaflet';
import { Maximize2, MapPin, Map as MapIcon, Loader2, AlertCircle } from 'lucide-react';
import { API_ENDPOINTS, authFetch } from '../config';

function normalizeWarningLevel(raw) {
  if (!raw) return 'NORMAL';
  const str = String(raw).toUpperCase().trim();
  if (str.includes('AWAS')) return 'AWAS';
  if (str.includes('SIAGA')) return 'SIAGA';
  if (str.includes('WASPADA')) return 'WASPADA';
  return 'NORMAL';
}

const EMPTY_SAVED_MAP_MESSAGE = 'Belum ada peta peringatan dini yang disimpan untuk periode ini.';

const SHORT_MONTHS_ID = ['Jan', 'Feb', 'Mar', 'Apr', 'Mei', 'Jun', 'Jul', 'Agu', 'Sep', 'Okt', 'Nov', 'Des'];
const FULL_MONTHS_ID = [
  'Januari', 'Februari', 'Maret', 'April', 'Mei', 'Juni',
  'Juli', 'Agustus', 'September', 'Oktober', 'November', 'Desember',
];

function escapePopupHtml(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function formatPopupKabkot(rawKab) {
  const s = String(rawKab || '').trim();
  if (!s) return 'Provinsi Kepulauan Riau';
  const up = s.toUpperCase();
  if (up === 'BATAM' || up === 'KOTA BATAM') return 'Kota Batam';
  if (up === 'TANJUNGPINANG' || up === 'TANJUNG PINANG' || up === 'KOTA TANJUNGPINANG' || up === 'KOTA TANJUNG PINANG') {
    return 'Kota Tanjungpinang';
  }
  if (up === 'BINTAN' || up === 'KABUPATEN BINTAN' || up === 'KAB. BINTAN') return 'Kab. Bintan';
  if (up === 'KARIMUN' || up === 'KABUPATEN KARIMUN' || up === 'KAB. KARIMUN') return 'Kab. Karimun';
  if (up === 'LINGGA' || up === 'KABUPATEN LINGGA' || up === 'KAB. LINGGA') return 'Kab. Lingga';
  if (up === 'NATUNA' || up === 'KABUPATEN NATUNA' || up === 'KAB. NATUNA') return 'Kab. Natuna';
  if (up.includes('ANAMBAS')) return 'Kab. Kepulauan Anambas';
  return s.replace(/^kabupaten\s+/i, 'Kab. ');
}

function formatPopupPeriodValidity(pid, fallbackLabel) {
  const m = String(pid || '').trim().match(/^(\d{4})-(\d{1,2})-das([123])$/i);
  if (!m) return fallbackLabel || pid || '-';
  const year = parseInt(m[1], 10);
  const month = parseInt(m[2], 10);
  const das = parseInt(m[3], 10);
  const roman = das === 1 ? 'I' : das === 2 ? 'II' : 'III';
  const fullMonth = FULL_MONTHS_ID[month - 1] || '';
  const shortMonth = SHORT_MONTHS_ID[month - 1] || '';
  const lastDay = new Date(year, month, 0).getDate();
  const rangeStr = das === 1
    ? `1–10 ${shortMonth} ${year}`
    : das === 2
    ? `11–20 ${shortMonth} ${year}`
    : `21–${lastDay} ${shortMonth} ${year}`;
  const baseLabel = fallbackLabel || `Dasarian ${roman} ${fullMonth} ${year}`;
  return `${baseLabel} (${rangeStr})`;
}

function formatPopupTimestampWib(rawTimestamp) {
  const s = String(rawTimestamp || '').trim();
  const m = s.match(/^(\d{4})-(\d{2})-(\d{2})[T\s](\d{2}):(\d{2})/);
  if (!m) return s ? `${s} WIB` : '-';
  const [, yyyy, mm, dd, hh, min] = m;
  const monShort = SHORT_MONTHS_ID[parseInt(mm, 10) - 1] || mm;
  return `${dd} ${monShort} ${yyyy}, ${hh}:${min} WIB`;
}

function getFinalPopupTheme(level) {
  switch (level) {
    case 'AWAS':
      return { bg: '#fef2f2', border: '#ef4444', text: '#991b1b', dot: '#dc2626', title: 'Awas' };
    case 'SIAGA':
      return { bg: '#fff7ed', border: '#f97316', text: '#9a3412', dot: '#ea580c', title: 'Siaga' };
    case 'WASPADA':
      return { bg: '#fefce8', border: '#eab308', text: '#854d0e', dot: '#ca8a04', title: 'Waspada' };
    case 'AMAN':
      return { bg: '#ecfdf5', border: '#10b981', text: '#065f46', dot: '#059669', title: 'Aman' };
    default:
      return { bg: '#f1f5f9', border: '#94a3b8', text: '#334155', dot: '#64748b', title: 'Data Tidak Cukup' };
  }
}

export default function MapLeaflet({
  stations = [],
  selectedStation,
  onSelectStation,
  active = true,
  focusTrigger = 0,
  activeHazard = 'PDKM', // Drives station marker status coloring in Titik Pos Hujan mode
  periodId = null,
  periodLabel = null,
  pdchtResolution = 'DASARIAN',
  savedMapRefreshKey = 0,
  // Controlled shared state for synchronized left map + right Daftar Status Kecamatan panel
  mapViewMode: controlledMapViewMode,
  onChangeMapViewMode,
  historicalData: controlledHistoricalData,
  historicalLoading: controlledHistoricalLoading,
  historicalError: controlledHistoricalError,
  selectedSavedHazard: controlledSelectedSavedHazard,
  onSelectSavedHazard,
  selectedHistoricalKecId = null,
  historicalFocusNonce = 0,
  onSelectHistoricalKecamatan,
}) {
  const mapContainerRef = useRef(null);
  const mapInstanceRef = useRef(null);
  const markersLayerRef = useRef(null);

  const isControlledHistorical = typeof onChangeMapViewMode === 'function';

  // Internal fallback state (used only if component is rendered standalone without App.jsx controller)
  const [internalMapViewMode, setInternalMapViewMode] = useState('stations');
  const [internalHistoricalData, setInternalHistoricalData] = useState(null);
  const [internalHistoricalLoading, setInternalHistoricalLoading] = useState(false);
  const [internalHistoricalError, setInternalHistoricalError] = useState(null);
  const [internalSelectedSavedHazard, setInternalSelectedSavedHazard] = useState(null);
  const historicalSeqRef = useRef(0);
  const historicalAbortRef = useRef(null);

  const mapViewMode = isControlledHistorical ? (controlledMapViewMode || 'stations') : internalMapViewMode;
  const setMapViewMode = isControlledHistorical ? onChangeMapViewMode : setInternalMapViewMode;
  const historicalData = isControlledHistorical ? controlledHistoricalData : internalHistoricalData;
  const historicalLoading = isControlledHistorical ? Boolean(controlledHistoricalLoading) : internalHistoricalLoading;
  const historicalError = isControlledHistorical ? controlledHistoricalError : internalHistoricalError;
  const selectedSavedHazard = isControlledHistorical ? controlledSelectedSavedHazard : internalSelectedSavedHazard;
  const setSelectedSavedHazard = isControlledHistorical
    ? (val) => onSelectSavedHazard && onSelectSavedHazard(val)
    : setInternalSelectedSavedHazard;

  // Vector Boundary & ZOM Layer State (used in Titik Pos Hujan mode)
  const [showKabkot, setShowKabkot] = useState(false);
  const [showKecamatan, setShowKecamatan] = useState(false);
  const [showZom, setShowZom] = useState(false);
  const [decisionPayload, setDecisionPayload] = useState(null);

  const kabkotLayerRef = useRef(null);
  const kecamatanLayerRef = useRef(null);
  const zomLayerRef = useRef(null);
  const historicalWarningLayerRef = useRef(null);
  const historicalLayerByIdRef = useRef({});
  const highlightTimerRef = useRef(null);
  const geoCacheRef = useRef({});

  // Clear old historical map layer whenever periodId changes (and reset internal state if uncontrolled)
  useEffect(() => {
    if (!isControlledHistorical) {
      if (historicalAbortRef.current) {
        historicalAbortRef.current.abort();
        historicalAbortRef.current = null;
      }
      historicalSeqRef.current += 1;
      setInternalMapViewMode('stations');
      setInternalHistoricalData(null);
      setInternalHistoricalError(null);
      setInternalHistoricalLoading(false);
      setInternalSelectedSavedHazard(null);
    }

    const map = mapInstanceRef.current;
    if (map && historicalWarningLayerRef.current && map.hasLayer(historicalWarningLayerRef.current)) {
      map.removeLayer(historicalWarningLayerRef.current);
      historicalWarningLayerRef.current = null;
    }
    historicalLayerByIdRef.current = {};
  }, [periodId, isControlledHistorical]);

  // Standalone fallback fetch when uncontrolled
  const loadHistoricalWarningMaps = useCallback(async (targetPeriodId) => {
    if (isControlledHistorical) return;
    if (!targetPeriodId) {
      setInternalHistoricalData(null);
      setInternalSelectedSavedHazard(null);
      return;
    }
    if (historicalAbortRef.current) {
      historicalAbortRef.current.abort();
    }
    const controller = new AbortController();
    historicalAbortRef.current = controller;
    const reqSeq = ++historicalSeqRef.current;

    setInternalHistoricalLoading(true);
    setInternalHistoricalError(null);
    setInternalHistoricalData(null);
    setInternalSelectedSavedHazard(null);

    try {
      const res = await authFetch(API_ENDPOINTS.GENERATOR_OUTPUT_HISTORICAL_MAP(targetPeriodId), {
        signal: controller.signal,
      });
      if (reqSeq !== historicalSeqRef.current) return;
      if (!res.ok) {
        const errJson = await res.json().catch(() => ({}));
        throw new Error(errJson.detail || `Gagal memuat peta tersimpan (HTTP ${res.status})`);
      }
      const data = await res.json();
      if (reqSeq !== historicalSeqRef.current) return;
      if (data.period_id && String(data.period_id) !== String(targetPeriodId)) return;

      setInternalHistoricalData(data);
      const avail = Array.isArray(data.available_hazards) ? data.available_hazards : [];
      if (avail.length > 0) {
        setInternalSelectedSavedHazard((prev) => (prev && avail.includes(prev) ? prev : avail[0]));
      } else {
        setInternalSelectedSavedHazard(null);
      }
    } catch (err) {
      if (err?.name === 'AbortError') return;
      if (reqSeq !== historicalSeqRef.current) return;
      setInternalHistoricalError(err.message || 'Gagal memuat peta peringatan dini tersimpan.');
    } finally {
      if (reqSeq === historicalSeqRef.current) {
        setInternalHistoricalLoading(false);
      }
    }
  }, [isControlledHistorical]);

  useEffect(() => {
    if (!isControlledHistorical && mapViewMode === 'warning_map' && periodId) {
      loadHistoricalWarningMaps(periodId);
    }
  }, [isControlledHistorical, mapViewMode, periodId, savedMapRefreshKey, loadHistoricalWarningMaps]);

  // Fetch standardized decision JSON only when optional Kab/Kota or Kecamatan overlays are toggled in Titik Pos Hujan mode
  useEffect(() => {
    if (mapViewMode !== 'stations' || (!showKabkot && !showKecamatan)) return;
    let isMounted = true;
    const loadDecisionJson = async () => {
      try {
        const res = await authFetch(API_ENDPOINTS.SIH3_PUBLICATION_PREVIEW, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            period_id: periodId || null,
            pdcht_resolution: pdchtResolution || 'DASARIAN',
          }),
        });
        if (res.ok) {
          const json = await res.json();
          if (isMounted && json?.payload) {
            setDecisionPayload(json.payload);
          }
        }
      } catch (err) {
        console.warn('Gagal memuat JSON keputusan standar untuk layer overlay:', err);
      }
    };
    loadDecisionJson();
    return () => {
      isMounted = false;
    };
  }, [mapViewMode, showKabkot, showKecamatan, periodId, pdchtResolution]);

  const regionDecisionByKey = useMemo(() => {
    const map = {};
    if (decisionPayload?.regions) {
      decisionPayload.regions.forEach((r) => {
        if (r.sih3_polygon_key) map[r.sih3_polygon_key.toUpperCase()] = r;
        if (r.region_name) map[r.region_name.toUpperCase()] = r;
        if (r.region_code) map[r.region_code] = r;
      });
    }
    return map;
  }, [decisionPayload]);

  const kecamatanDecisionById = useMemo(() => {
    const map = {};
    if (decisionPayload?.kecamatan) {
      decisionPayload.kecamatan.forEach((k) => {
        if (k.kecamatan_id) map[k.kecamatan_id.toUpperCase()] = k;
      });
    }
    return map;
  }, [decisionPayload]);

  // Invalidate map size when toggled to active or window resizes
  useEffect(() => {
    if (active && mapInstanceRef.current) {
      const timer = setTimeout(() => {
        mapInstanceRef.current?.invalidateSize();
      }, 60);
      return () => clearTimeout(timer);
    }
  }, [active]);

  useEffect(() => {
    const handleResize = () => {
      if (mapInstanceRef.current) {
        mapInstanceRef.current.invalidateSize();
      }
    };
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, []);

  // Tight Operational Bounding Box of Kepulauan Riau
  // Covers Karimun (103.28E) to Natuna/Serasan (109.12E) and Lingga (-0.85S) to Pulau Laut Natuna (4.80N)
  const KEPRI_BOUNDS = [
    [-0.85, 103.26],
    [4.80, 109.12],
  ];

  const fitKepriBounds = useCallback((map, animate = false) => {
    if (!map) return;
    map.fitBounds(KEPRI_BOUNDS, {
      paddingTopLeft: [14, 48],
      paddingBottomRight: [14, 38],
      animate,
      duration: animate ? 0.75 : 0,
    });
  }, []);

  // Initialize Leaflet Map once
  useEffect(() => {
    if (!mapContainerRef.current) return;
    if (mapInstanceRef.current) return;

    const map = L.map(mapContainerRef.current, {
      minZoom: 5,
      maxZoom: 18,
      zoomSnap: 0.25,
      zoomDelta: 0.5,
      zoomControl: false,
    });

    fitKepriBounds(map, false);
    L.control.zoom({ position: 'bottomleft' }).addTo(map);

    const osmLayer = L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors | DSS-PIK BMKG Kepri',
    });
    osmLayer.addTo(map);

    // Dedicated non-interactive pane above default overlayPane (400) so Kab/Kota,
    // Kecamatan, and ZOM borders render cleanly above Peta Final polygons without
    // intercepting clicks or hover tooltips on underlying kecamatan features.
    const boundaryPane = map.createPane('boundaryOverlayPane');
    boundaryPane.style.zIndex = '460';
    boundaryPane.style.pointerEvents = 'none';

    const markersLayer = L.layerGroup().addTo(map);
    markersLayerRef.current = markersLayer;
    mapInstanceRef.current = map;

    let userMoved = false;
    const markUserMoved = () => { userMoved = true; };
    map.on('dragstart zoomstart', markUserMoved);

    // Re-measure after initial 50:50 layout paints so fractional zoom snaps closer to Kepri
    const initFitTimer = setTimeout(() => {
      if (mapInstanceRef.current && !userMoved) {
        mapInstanceRef.current.invalidateSize({ animate: false });
        fitKepriBounds(mapInstanceRef.current, false);
      }
    }, 120);

    // Automatically re-measure Leaflet canvas whenever container resizes (e.g., sidebar open/close)
    let resizeObserver = null;
    if (typeof ResizeObserver !== 'undefined' && mapContainerRef.current) {
      resizeObserver = new ResizeObserver(() => {
        if (mapInstanceRef.current) {
          mapInstanceRef.current.invalidateSize({ animate: false });
        }
      });
      resizeObserver.observe(mapContainerRef.current);
    }

    return () => {
      clearTimeout(initFitTimer);
      map.off('dragstart zoomstart', markUserMoved);
      if (resizeObserver) {
        resizeObserver.disconnect();
      }
      map.remove();
      mapInstanceRef.current = null;
    };
  }, [fitKepriBounds]);

  // Render SAVED HISTORICAL FINAL WARNING MAP (Polygon-Fill-Only, 80 official GDB kecamatan, NO recalculation)
  useEffect(() => {
    const map = mapInstanceRef.current;
    if (!map) return;

    if (highlightTimerRef.current) {
      clearTimeout(highlightTimerRef.current);
      highlightTimerRef.current = null;
    }
    if (historicalWarningLayerRef.current && map.hasLayer(historicalWarningLayerRef.current)) {
      map.removeLayer(historicalWarningLayerRef.current);
      historicalWarningLayerRef.current = null;
    }
    historicalLayerByIdRef.current = {};

    if (mapViewMode !== 'warning_map' || !selectedSavedHazard || !historicalData?.maps?.[selectedSavedHazard]) {
      return;
    }

    const savedEntry = historicalData.maps[selectedSavedHazard];
    const geojson = savedEntry?.geojson;
    if (!geojson || !Array.isArray(geojson.features)) return;

    const layerMap = {};
    const layer = L.geoJSON(geojson, {
      style: (feature) => {
        const props = feature.properties || {};
        // Strictly polygon-fill-only (no stroke, weight 0, no duplicate boundary overlay)
        return {
          stroke: false,
          weight: 0,
          fill: true,
          fillColor: props.fillColor || '#94A3B8',
          fillOpacity: props.fillOpacity ?? 0.58,
        };
      },
      onEachFeature: (feature, l) => {
        const p = feature.properties || {};
        const kid = p.kecamatan_id || '';
        const kecName = p.kecamatan_name || kid || 'Kecamatan';
        const kabDisplay = formatPopupKabkot(p.kabkot || p.region_name || '');
        const lvl = String(p.warning_level || 'INSUFFICIENT_DATA').toUpperCase();
        const lvlLabel = lvl === 'INSUFFICIENT_DATA' ? 'Data Tidak Cukup' : lvl;
        const hz = String(p.hazard_type || selectedSavedHazard || 'AMAN').toUpperCase();
        const theme = getFinalPopupTheme(lvl);
        const heroBadgeText = hz === 'AMAN' ? 'AMAN' : `${hz} &bull; ${lvlLabel}`;
        const validityText = formatPopupPeriodValidity(
          p.period_id || periodId,
          geojson?.metadata?.period_label || periodLabel
        );
        const updatedText = formatPopupTimestampWib(p.saved_at || savedEntry?.snapshot?.saved_at);
        const zomLabel =
          p.zom_label ||
          (Array.isArray(p.zom_codes) && p.zom_codes.length > 0 ? p.zom_codes.join(', ') : 'Tidak tersedia');

        let keterangan = 'Tidak terdeteksi potensi bahaya iklim / kondisi normal.';
        if (lvl === 'INSUFFICIENT_DATA') {
          keterangan = 'Data pengamatan atau evaluasi belum mencukupi untuk penetapan status.';
        } else if (lvl === 'WASPADA' || lvl === 'SIAGA' || lvl === 'AWAS') {
          keterangan = hz === 'PDCHT'
            ? `Potensi curah hujan tinggi kategori ${theme.title}.`
            : `Potensi kekeringan meteorologis kategori ${theme.title}.`;
        }
        const overrideNoteHtml = p.override_reason
          ? `<div class="final-popup-note"><strong>Catatan:</strong> ${escapePopupHtml(p.override_reason)}</div>`
          : '';

        if (kid) {
          layerMap[kid] = l;
        }

        l.bindTooltip(
          `<strong>Kec. ${escapePopupHtml(kecName)}</strong> (${escapePopupHtml(kabDisplay)}) &bull; <strong>${hz === 'AMAN' ? 'AMAN' : `${hz}: ${lvlLabel}`}</strong>`,
          { sticky: true }
        );
        l.bindPopup(
          `<div class="final-kec-popup-card">
            <div class="final-popup-header">
              <div class="final-popup-kec">Kec. ${escapePopupHtml(kecName)}</div>
              <div class="final-popup-kab">${escapePopupHtml(kabDisplay)}</div>
            </div>
            <div class="final-popup-hero" style="background:${theme.bg};border:1px solid ${theme.border};color:${theme.text};">
              <span class="final-popup-dot" style="background:${theme.dot};"></span>
              <span>${heroBadgeText}</span>
            </div>
            <div class="final-popup-meta">
              <div class="final-popup-meta-row">
                <span class="final-popup-meta-label">Periode Berlaku</span>
                <span class="final-popup-meta-value">${escapePopupHtml(validityText)}</span>
              </div>
              <div class="final-popup-meta-row">
                <span class="final-popup-meta-label">Zona Musim (ZOM)</span>
                <span class="final-popup-meta-value">${escapePopupHtml(zomLabel)}</span>
              </div>
              <div class="final-popup-meta-row">
                <span class="final-popup-meta-label">Keterangan</span>
                <span class="final-popup-meta-value">${escapePopupHtml(keterangan)}</span>
              </div>
              ${overrideNoteHtml}
            </div>
            <div class="final-popup-footer">Pembaruan: ${escapePopupHtml(updatedText)}</div>
          </div>`,
          { maxWidth: 300, className: 'dsspik-final-kec-popup' }
        );
        l.on('click', () => {
          if (onSelectHistoricalKecamatan && kid) {
            onSelectHistoricalKecamatan(kid, false);
          }
        });
      },
    });

    historicalWarningLayerRef.current = layer;
    historicalLayerByIdRef.current = layerMap;
    layer.addTo(map);
  }, [mapViewMode, historicalData, selectedSavedHazard, onSelectHistoricalKecamatan, periodId, periodLabel]);

  // Bidirectional focus & temporary highlight when user clicks a kecamatan in Daftar Status Kecamatan
  useEffect(() => {
    const map = mapInstanceRef.current;
    if (!map || mapViewMode !== 'warning_map' || !selectedHistoricalKecId || historicalFocusNonce <= 0) {
      return;
    }
    const targetLayer = historicalLayerByIdRef.current[selectedHistoricalKecId];
    if (!targetLayer) return;

    try {
      const bounds = targetLayer.getBounds();
      if (bounds && bounds.isValid()) {
        map.fitBounds(bounds, { padding: [55, 55], maxZoom: 11, animate: true });
      }
      // Reset any previous styles to strict polygon-fill-only first
      if (historicalWarningLayerRef.current) {
        historicalWarningLayerRef.current.eachLayer((lyr) => {
          const p = lyr.feature?.properties || {};
          lyr.setStyle({
            stroke: false,
            weight: 0,
            fill: true,
            fillColor: p.fillColor || '#94A3B8',
            fillOpacity: p.fillOpacity ?? 0.58,
          });
        });
      }
      // Temporary highlight on focused kecamatan polygon + open popup
      const props = targetLayer.feature?.properties || {};
      targetLayer.setStyle({
        stroke: true,
        color: '#0f172a',
        weight: 3,
        fill: true,
        fillColor: props.fillColor || '#94A3B8',
        fillOpacity: 0.78,
      });
      if (typeof targetLayer.bringToFront === 'function') {
        targetLayer.bringToFront();
      }
      if (bounds && bounds.isValid()) {
        targetLayer.openPopup(bounds.getCenter());
      } else {
        targetLayer.openPopup();
      }

      if (highlightTimerRef.current) clearTimeout(highlightTimerRef.current);
      highlightTimerRef.current = setTimeout(() => {
        try {
          targetLayer.setStyle({
            stroke: false,
            weight: 0,
            fill: true,
            fillColor: props.fillColor || '#94A3B8',
            fillOpacity: props.fillOpacity ?? 0.58,
          });
        } catch {
          // Layer may have been removed on period change
        }
      }, 2600);
    } catch (err) {
      console.warn('Gagal memfokuskan kecamatan pada peta:', err);
    }
  }, [mapViewMode, selectedHistoricalKecId, historicalFocusNonce]);

  // Handle Batas Kabupaten / Kota Layer (active in both Pos Hujan and Peta Final modes)
  useEffect(() => {
    const map = mapInstanceRef.current;
    if (!map) return;

    if (kabkotLayerRef.current && map.hasLayer(kabkotLayerRef.current)) {
      map.removeLayer(kabkotLayerRef.current);
      kabkotLayerRef.current = null;
    }

    if (showKabkot) {
      let cancelled = false;
      const isFinalMode = mapViewMode === 'warning_map';
      const fetchKabkot = async () => {
        try {
          let data = geoCacheRef.current['kabkot'];
          if (!data) {
            const res = await authFetch(API_ENDPOINTS.GEO_LAYER('kabkot'));
            if (res.ok) {
              data = await res.json();
              geoCacheRef.current['kabkot'] = data;
            }
          }
          if (cancelled || !data || !mapInstanceRef.current) return;
          const layer = L.geoJSON(
            data,
            isFinalMode
              ? {
                  pane: 'boundaryOverlayPane',
                  interactive: false,
                  style: {
                    color: '#0284c7',
                    weight: 2,
                    fill: false,
                    fillOpacity: 0,
                    opacity: 0.9,
                  },
                }
              : {
                  style: {
                    color: '#0284c7',
                    weight: 2,
                    fill: false,
                    opacity: 0.85,
                  },
                  onEachFeature: (feature, l) => {
                    const rawName = feature.properties?.region_name || feature.properties?.name || feature.properties?.KABKOT || 'Kabupaten/Kota';
                    const normKey = String(rawName).trim().toUpperCase();
                    const regDec = regionDecisionByKey[normKey]
                      || regionDecisionByKey[`KOTA ${normKey}`]
                      || regionDecisionByKey[`KABUPATEN ${normKey}`];

                    if (regDec) {
                      const ovStatus = regDec.overall_region_status || 'AMAN';
                      const pdkmFin = regDec.hazard_assessments?.PDKM?.final_level || 'AMAN';
                      const pdchtFin = regDec.hazard_assessments?.PDCHT?.final_level || 'AMAN';
                      const covPct = regDec.data_coverage?.coverage_percentage ?? regDec.station_coverage?.percentage ?? 0;
                      l.bindTooltip(
                        `<strong>${regDec.region_name}</strong> &bull; Status: <strong>${ovStatus}</strong> (PDKM: ${pdkmFin} | PDCHT: ${pdchtFin})`,
                        { sticky: true }
                      );
                      l.bindPopup(
                        `<div style="font-size:12px;line-height:1.45;color:var(--text-primary, #1e293b);">
                          <div style="font-weight:700;font-size:13px;border-bottom:1px solid var(--border-subtle, #cbd5e1);padding-bottom:3px;margin-bottom:5px;">
                            ${regDec.region_name} (${regDec.region_code})
                          </div>
                          <div><strong>Status Akhir Wilayah:</strong> ${ovStatus}</div>
                          <div><strong>PDKM:</strong> ${pdkmFin} (Rek: ${regDec.hazard_assessments?.PDKM?.recommended_level || '—'})</div>
                          <div><strong>PDCHT:</strong> ${pdchtFin} (Rek: ${regDec.hazard_assessments?.PDCHT?.recommended_level || '—'})</div>
                          <div><strong>Cakupan Data:</strong> ${regDec.data_coverage?.valid_stations ?? 0}/${regDec.data_coverage?.total_stations ?? 0} pos (${covPct}%)</div>
                        </div>`,
                        { maxWidth: 280 }
                      );
                    } else {
                      l.bindTooltip(rawName, { sticky: true });
                    }
                  },
                }
          );
          if (kabkotLayerRef.current && mapInstanceRef.current.hasLayer(kabkotLayerRef.current)) {
            mapInstanceRef.current.removeLayer(kabkotLayerRef.current);
          }
          kabkotLayerRef.current = layer;
          layer.addTo(mapInstanceRef.current);
          if (isFinalMode && typeof layer.bringToFront === 'function') {
            layer.bringToFront();
          }
        } catch (err) {
          console.warn('Gagal memuat layer batas kabupaten/kota:', err);
        }
      };
      fetchKabkot();
      return () => {
        cancelled = true;
      };
    }
  }, [mapViewMode, showKabkot, regionDecisionByKey]);

  // Handle Batas Kecamatan Layer (active in both Pos Hujan and Peta Final modes)
  useEffect(() => {
    const map = mapInstanceRef.current;
    if (!map) return;

    if (kecamatanLayerRef.current && map.hasLayer(kecamatanLayerRef.current)) {
      map.removeLayer(kecamatanLayerRef.current);
      kecamatanLayerRef.current = null;
    }

    if (showKecamatan) {
      let cancelled = false;
      const isFinalMode = mapViewMode === 'warning_map';
      const fetchKec = async () => {
        try {
          let data = geoCacheRef.current['kecamatan'];
          if (!data) {
            const res = await authFetch(API_ENDPOINTS.GEO_LAYER('kecamatan'));
            if (res.ok) {
              data = await res.json();
              geoCacheRef.current['kecamatan'] = data;
            }
          }
          if (cancelled || !data || !mapInstanceRef.current) return;
          const layer = L.geoJSON(
            data,
            isFinalMode
              ? {
                  pane: 'boundaryOverlayPane',
                  interactive: false,
                  style: {
                    stroke: true,
                    color: '#334155',
                    weight: 1.15,
                    fill: false,
                    fillOpacity: 0,
                    opacity: 0.85,
                  },
                }
              : {
                  style: (feature) => {
                    const kab = String(feature.properties?.KABKOT || '').trim().toUpperCase();
                    const kec = String(feature.properties?.KECAMATAN || '').trim().toUpperCase();
                    const kid = feature.properties?.kecamatan_id || `${kab}_${kec}`.replace(/\s+/g, '_');
                    const kDec = kecamatanDecisionById[kid];
                    const st = activeHazard === 'PDCHT'
                      ? (kDec?.hazard_assessments?.PDCHT?.final_level || kDec?.overall_status || 'AMAN')
                      : (kDec?.hazard_assessments?.PDKM?.final_level || kDec?.overall_status || 'AMAN');
                    const fillColor = st === 'AWAS' ? '#ef4444' : st === 'SIAGA' ? '#f97316' : st === 'WASPADA' ? '#eab308' : st === 'INSUFFICIENT_DATA' ? '#94a3b8' : '#22c55e';
                    return {
                      stroke: false,
                      weight: 0,
                      fill: true,
                      fillColor,
                      fillOpacity: kDec ? 0.42 : 0.08,
                    };
                  },
                  onEachFeature: (feature, l) => {
                    const kec = feature.properties?.KECAMATAN || 'Kecamatan';
                    const kabRaw = feature.properties?.KABKOT || '';
                    const kabLabel = feature.properties?.region_name || kabRaw;
                    const kid = feature.properties?.kecamatan_id || `${String(kabRaw).trim().toUpperCase()}_${String(kec).trim().toUpperCase()}`.replace(/\s+/g, '_');
                    const kDec = kecamatanDecisionById[kid];

                    if (kDec) {
                      const ov = kDec.overall_status || kDec.final_decision?.level || 'AMAN';
                      l.bindTooltip(
                        `<strong>Kec. ${kDec.kecamatan_name}</strong> (${kDec.kabkot}) &bull; <strong>${ov}</strong>`,
                        { sticky: true }
                      );
                    } else {
                      l.bindTooltip(`Kec. ${kec} (${kabLabel})`, { sticky: true });
                    }
                  },
                }
          );
          if (kecamatanLayerRef.current && mapInstanceRef.current.hasLayer(kecamatanLayerRef.current)) {
            mapInstanceRef.current.removeLayer(kecamatanLayerRef.current);
          }
          kecamatanLayerRef.current = layer;
          layer.addTo(mapInstanceRef.current);
          if (isFinalMode && typeof layer.bringToFront === 'function') {
            layer.bringToFront();
          }
        } catch (err) {
          console.warn('Gagal memuat layer kecamatan:', err);
        }
      };
      fetchKec();
      return () => {
        cancelled = true;
      };
    }
  }, [mapViewMode, showKecamatan, kecamatanDecisionById, activeHazard]);

  // Handle Zona Musim (ZOM) Layer (active in both Pos Hujan and Peta Final modes)
  useEffect(() => {
    const map = mapInstanceRef.current;
    if (!map) return;

    if (zomLayerRef.current && map.hasLayer(zomLayerRef.current)) {
      map.removeLayer(zomLayerRef.current);
      zomLayerRef.current = null;
    }

    if (showZom) {
      let cancelled = false;
      const isFinalMode = mapViewMode === 'warning_map';
      const fetchZom = async () => {
        try {
          let data = geoCacheRef.current['zom'];
          let analysisData = geoCacheRef.current['zom_analysis'];
          if (!data) {
            const res = await authFetch(API_ENDPOINTS.GEO_LAYER('zom'));
            if (res.ok) {
              data = await res.json();
              geoCacheRef.current['zom'] = data;
            }
          }
          if (!isFinalMode && !analysisData) {
            const resA = await authFetch(API_ENDPOINTS.GEO_ZOM_ANALYSIS());
            if (resA.ok) {
              analysisData = await resA.json();
              geoCacheRef.current['zom_analysis'] = analysisData;
            }
          }

          if (cancelled || !data || !mapInstanceRef.current) return;

          const zomStatsMap = {};
          if (analysisData && analysisData.zom_polygons) {
            analysisData.zom_polygons.forEach((z) => {
              zomStatsMap[z.no_zom] = z;
            });
          }

          // High-contrast double-layer ZOM boundary:
          // 1) Crisp white contrast halo underneath so purple lines never blend into green/yellow hazard fills or blue ocean
          // 2) Vivid violet primary stroke above with subtle hover fill in Pos Hujan mode
          const haloLayer = L.geoJSON(data, {
            pane: 'boundaryOverlayPane',
            interactive: false,
            style: {
              color: '#ffffff',
              weight: 5.2,
              opacity: 0.85,
              fill: false,
              fillOpacity: 0,
            },
          });

          const baseZomStyle = isFinalMode
            ? {
                color: '#6d28d9',
                weight: 2.8,
                dashArray: '8 4',
                fill: false,
                fillOpacity: 0,
                opacity: 0.96,
              }
            : {
                color: '#6d28d9',
                weight: 2.6,
                dashArray: '8 4',
                fillColor: '#8b5cf6',
                fillOpacity: 0.08,
                opacity: 0.95,
              };

          const strokeLayer = L.geoJSON(data, {
            pane: 'boundaryOverlayPane',
            interactive: !isFinalMode,
            style: baseZomStyle,
            onEachFeature: isFinalMode
              ? undefined
              : (feature, l) => {
                  const p = feature.properties || {};
                  const zomCode = p.NO_ZOM || 'ZOM';
                  const zomType = p.ZOM || '';
                  const stats = zomStatsMap[zomCode];
                  l.bindTooltip(
                    `<strong>${zomCode}</strong> (${zomType}) &bull; ${stats ? `${stats.station_count} pos` : ''}`,
                    { sticky: true }
                  );
                  l.on('mouseover', () => {
                    l.setStyle({ weight: 3.4, fillOpacity: 0.18, opacity: 1 });
                  });
                  l.on('mouseout', () => {
                    l.setStyle(baseZomStyle);
                  });
                },
          });

          const layer = L.layerGroup([haloLayer, strokeLayer]);
          if (zomLayerRef.current && mapInstanceRef.current.hasLayer(zomLayerRef.current)) {
            mapInstanceRef.current.removeLayer(zomLayerRef.current);
          }
          zomLayerRef.current = layer;
          layer.addTo(mapInstanceRef.current);
          if (typeof haloLayer.bringToFront === 'function') haloLayer.bringToFront();
          if (typeof strokeLayer.bringToFront === 'function') strokeLayer.bringToFront();
        } catch (err) {
          console.warn('Gagal memuat layer Zona Musim (ZOM):', err);
        }
      };
      fetchZom();
      return () => {
        cancelled = true;
      };
    }
  }, [mapViewMode, showZom]);

  // Update Station Markers (ONLY visible in Titik Pos Hujan mode — hidden in Peta Peringatan Dini mode)
  useEffect(() => {
    const map = mapInstanceRef.current;
    const markersLayer = markersLayerRef.current;
    if (!map || !markersLayer) return;

    markersLayer.clearLayers();
    if (mapViewMode !== 'stations') {
      return;
    }

    const bounds = [];

    stations.forEach((station) => {
      if (station.latitude == null || station.longitude == null) return;
      const lat = parseFloat(station.latitude);
      const lng = parseFloat(station.longitude);
      bounds.push([lat, lng]);

      const isSelected = selectedStation && selectedStation.station_id === station.station_id;
      const rawStatus = activeHazard === 'PDCHT'
        ? (station.pdcht_status || 'NORMAL')
        : (station.pdkm_status || 'NORMAL');

      const isIncomplete = rawStatus === 'INCOMPLETE' || rawStatus === 'INSUFFICIENT_DATA';
      const level = normalizeWarningLevel(rawStatus);

      let iconHtml = '';
      let iconSize = [18, 18];
      let iconAnchor = [9, 9];
      let zIndex = 100;

      if (level === 'AWAS') {
        iconSize = [32, 32];
        iconAnchor = [16, 16];
        zIndex = 2000;
        iconHtml = `
          <div class="custom-marker awas-marker ${isSelected ? 'selected' : ''}" title="${station.station_name} (AWAS)">
            <div class="pulse-ring awas-ring"></div>
            <div class="marker-core awas-core">!</div>
          </div>
        `;
      } else if (level === 'SIAGA') {
        iconSize = [28, 28];
        iconAnchor = [14, 14];
        zIndex = 1500;
        iconHtml = `
          <div class="custom-marker siaga-marker ${isSelected ? 'selected' : ''}" title="${station.station_name} (SIAGA)">
            <div class="pulse-ring siaga-ring"></div>
            <div class="marker-core siaga-core">▲</div>
          </div>
        `;
      } else if (level === 'WASPADA') {
        iconSize = [26, 26];
        iconAnchor = [13, 13];
        zIndex = 1000;
        iconHtml = `
          <div class="custom-marker waspada-marker ${isSelected ? 'selected' : ''}" title="${station.station_name} (WASPADA)">
            <div class="pulse-ring waspada-ring"></div>
            <div class="marker-core waspada-core">!</div>
          </div>
        `;
      } else if (isIncomplete) {
        iconSize = [22, 22];
        iconAnchor = [11, 11];
        zIndex = 60;
        iconHtml = `
          <div class="custom-marker incomplete-marker ${isSelected ? 'selected' : ''}" title="${station.station_name} (Evaluasi Tidak Lengkap)">
            <div class="marker-core incomplete-core">?</div>
          </div>
        `;
      } else {
        iconSize = [18, 18];
        iconAnchor = [9, 9];
        zIndex = 100;
        iconHtml = `
          <div class="custom-marker normal-marker ${isSelected ? 'selected' : ''}" title="${station.station_name} (NORMAL / AMAN)">
            <div class="marker-core normal-core"></div>
          </div>
        `;
      }

      const customIcon = L.divIcon({
        html: iconHtml,
        className: 'dsspik-leaflet-div-icon',
        iconSize,
        iconAnchor,
        popupAnchor: [0, -iconAnchor[1] - 4],
      });

      const marker = L.marker([lat, lng], {
        icon: customIcon,
        title: `${station.station_name} (${isIncomplete ? 'Tidak Lengkap' : level})`,
        zIndexOffset: zIndex + (isSelected ? 500 : 0),
      });

      const displayStatus = isIncomplete ? 'TIDAK LENGKAP' : level;
      const badgeClass = isIncomplete ? 'popup-badge level-incomplete' : `popup-badge level-${level.toLowerCase()}`;

      const popupContent = document.createElement('div');
      popupContent.className = 'marker-popup-content';
      popupContent.innerHTML = `
        <div class="popup-header">
          <div class="popup-header-tags">
            <span class="${badgeClass}">${displayStatus}</span>
          </div>
          <span class="popup-hazard">${isIncomplete ? 'DATA PARSIAL' : (activeHazard === 'PDCHT' ? 'PDCHT — Curah Hujan Tinggi' : 'PDKM — Kekeringan')}</span>
        </div>
        <h4 class="popup-station-name">${station.station_name}</h4>
        <div class="popup-details">
          <div class="popup-row">
            <span class="popup-k">ID:</span>
            <span class="popup-v font-mono">${station.station_id}</span>
          </div>
          <div class="popup-row">
            <span class="popup-k">Wilayah:</span>
            <span class="popup-v">${station.kabupaten}</span>
          </div>
          <div class="popup-row">
            <span class="popup-k">Jenis Pos:</span>
            <span class="popup-v">Stasiun Pengamatan</span>
          </div>
          <div class="popup-row">
            <span class="popup-k">ZOM / NOZOM:</span>
            <span class="popup-v font-mono">${String(station.station_id || '').trim().toLowerCase() === '21050101a' ? '<span style="color:#b45309;font-weight:600;">Belum terpetakan / Tidak masuk poligon ZOM</span>' : (station.nozom_prov ? `ZOM ${station.nozom_prov}` : 'Tidak tersedia')}</span>
          </div>
          <div class="popup-row">
            <span class="popup-k">HTH Terpantau:</span>
            <span class="popup-v font-mono bold">${station.hth_days_current != null ? `${station.hth_days_current} hari` : '—'}</span>
          </div>
          <div class="popup-row">
            <span class="popup-k">Target:</span>
            <span class="popup-v text-xs">${station.target_period_start || ''} s/d ${station.target_period_end || ''}</span>
          </div>
        </div>
        <button class="popup-btn-detail" id="btn-detail-${station.station_id}">
          Lihat Detail Stasiun &rarr;
        </button>
      `;

      popupContent.querySelector(`#btn-detail-${station.station_id}`).addEventListener('click', (e) => {
        e.stopPropagation();
        onSelectStation(station);
      });

      marker.bindPopup(popupContent, {
        closeButton: true,
        className: 'dsspik-leaflet-popup',
        maxWidth: 290,
      });

      marker.on('click', () => {
        onSelectStation(station);
      });

      marker.addTo(markersLayer);
    });

    if (bounds.length > 0 && stations.length < 57) {
      map.fitBounds(bounds, { padding: [40, 40], maxZoom: 10 });
    }
  }, [mapViewMode, stations, selectedStation, onSelectStation, activeHazard]);

  // Center on selected station
  useEffect(() => {
    const map = mapInstanceRef.current;
    if (!map || !selectedStation || mapViewMode !== 'stations') return;
    if (selectedStation.latitude != null && selectedStation.longitude != null) {
      map.flyTo([selectedStation.latitude, selectedStation.longitude], Math.max(map.getZoom(), 9), {
        duration: 1.0,
      });
    }
  }, [selectedStation, mapViewMode]);

  // Recenter on focusTrigger
  useEffect(() => {
    const map = mapInstanceRef.current;
    if (focusTrigger > 0 && map) {
      fitKepriBounds(map, true);
    }
  }, [focusTrigger, fitKepriBounds]);

  const handleRecenter = () => {
    const map = mapInstanceRef.current;
    if (!map) return;
    fitKepriBounds(map, true);
  };

  const availableSavedHazards = historicalData?.available_hazards || [];
  const activeSavedMeta = selectedSavedHazard
    ? historicalData?.maps?.[selectedSavedHazard]?.snapshot
    : null;

  return (
    <div className="map-wrapper">
      <div ref={mapContainerRef} className="leaflet-map-element" id="dsspik-map" />

      {/* Top Map Control Overlay */}
      <div className="map-floating-controls">
        {/* Primary 2-Mode Switcher: Pos Hujan | Peta Final */}
        <div className="map-hazard-mode-selector map-floating-capsule ds-lens bg-white/95 backdrop-blur-xs p-1 rounded-md border border-slate-200 shadow-xs flex items-center space-x-1">
          <button
            type="button"
            className={`map-seg-btn px-2.5 py-1 rounded-[5px] text-xs font-semibold transition-colors flex items-center space-x-1.5 ${
              mapViewMode === 'stations'
                ? 'active bg-[#1e3a5f] text-white'
                : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
            }`}
            onClick={() => setMapViewMode('stations')}
            title="Tampilkan titik lokasi 57 pos pengamatan hujan dan status evaluasinya"
          >
            <MapPin size={13} />
            <span>Pos Hujan</span>
          </button>
          <button
            type="button"
            className={`map-seg-btn px-2.5 py-1 rounded-[5px] text-xs font-semibold transition-colors flex items-center space-x-1.5 ${
              mapViewMode === 'warning_map'
                ? 'active bg-[#1e3a5f] text-white'
                : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
            }`}
            onClick={() => setMapViewMode('warning_map')}
            title="Tampilkan peta peringatan dini final yang telah disimpan forecaster untuk periode ini"
          >
            <MapIcon size={13} />
            <span>Peta Final</span>
          </button>
        </div>

        {/* Boundary Overlays: Always available in BOTH Pos Hujan and Peta Final modes */}
        <div className="map-layer-toggles map-floating-capsule ds-lens">
          <label className="layer-toggle-label" title="Tampilkan batas administratif Kabupaten/Kota (turunan resmi BATASWILAYAH_KECAMATAN.gdb)">
            <input
              type="checkbox"
              checked={showKabkot}
              onChange={(e) => setShowKabkot(e.target.checked)}
            />
            <span>Kab/Kota</span>
          </label>
          <label className="layer-toggle-label" title="Tampilkan batas Kecamatan">
            <input
              type="checkbox"
              checked={showKecamatan}
              onChange={(e) => setShowKecamatan(e.target.checked)}
            />
            <span>Kecamatan</span>
          </label>
          <label className="layer-toggle-label" title="Tampilkan batas Zona Musim (ZOM BMKG)">
            <input
              type="checkbox"
              checked={showZom}
              onChange={(e) => setShowZom(e.target.checked)}
            />
            <span>Zona Musim (ZOM)</span>
          </label>
        </div>

        {/* Peta Final: Quiet synced hazard indicator + optional AMAN view toggle (no duplicate PDKM/PDCHT switcher) */}
        {mapViewMode === 'warning_map' && !historicalLoading && availableSavedHazards.length > 0 && (
          <div className="map-saved-hazard-switcher map-floating-capsule ds-lens bg-white/95 backdrop-blur-xs p-1 rounded-md border border-slate-200 shadow-xs flex items-center space-x-1">
            {selectedSavedHazard && (
              <span
                className={`map-synced-mode-pill px-2.5 py-1 rounded-full text-[11px] font-semibold ${
                  selectedSavedHazard === 'PDCHT'
                    ? 'mode-pdcht'
                    : selectedSavedHazard === 'AMAN'
                    ? 'mode-aman'
                    : 'mode-pdkm'
                }`}
                title="Tersinkronisasi otomatis dengan pilihan bahaya aktif di bagian atas"
              >
                {selectedSavedHazard}
              </span>
            )}
            {availableSavedHazards.includes('AMAN') && selectedSavedHazard !== 'AMAN' && (
              <button
                type="button"
                onClick={() => setSelectedSavedHazard('AMAN')}
                className="map-seg-btn map-seg-aman px-2.5 py-1 rounded-[5px] text-xs font-semibold transition-colors text-slate-700 hover:bg-emerald-50 hover:text-[#15803d]"
                title="Lihat arsip status AMAN yang tersimpan untuk periode ini"
              >
                Lihat AMAN
              </button>
            )}
            {selectedSavedHazard === 'AMAN' && availableSavedHazards.includes(activeHazard) && (
              <button
                type="button"
                onClick={() => setSelectedSavedHazard(activeHazard)}
                className="map-seg-btn px-2.5 py-1 rounded-[5px] text-xs font-semibold transition-colors text-slate-700 hover:bg-slate-100"
              >
                Kembali ke {activeHazard}
              </button>
            )}
          </div>
        )}

        <button
          type="button"
          className="btn-map-control map-floating-capsule ds-lens"
          onClick={handleRecenter}
          title="Fokuskan kembali ke seluruh wilayah Kepulauan Riau"
        >
          <Maximize2 size={15} />
          <span>Fokus Kepri</span>
        </button>
      </div>

      {/* Loading / Error / Empty State Overlay for Peta Peringatan Dini */}
      {mapViewMode === 'warning_map' && historicalLoading && (
        <div className="absolute inset-0 z-[500] flex items-center justify-center bg-slate-900/20 backdrop-blur-[1px] pointer-events-none">
          <div className="bg-white rounded-xl border border-slate-200 shadow-lg px-4 py-3 flex items-center gap-2 text-xs font-semibold text-slate-700">
            <Loader2 size={16} className="spin text-emerald-700" />
            <span>Memuat peta final tersimpan...</span>
          </div>
        </div>
      )}

      {mapViewMode === 'warning_map' && !historicalLoading && historicalError && (
        <div className="absolute inset-0 z-[500] flex items-center justify-center pointer-events-none p-4">
          <div className="bg-rose-50 border border-rose-300 text-rose-900 rounded-xl shadow-lg px-4 py-3 max-w-sm text-xs flex items-center gap-2 pointer-events-auto">
            <AlertCircle size={16} className="shrink-0 text-rose-600" />
            <span>{historicalError}</span>
          </div>
        </div>
      )}

      {mapViewMode === 'warning_map' && !historicalLoading && !historicalError && historicalData && availableSavedHazards.length === 0 && (
        <div className="absolute inset-0 z-[500] flex items-center justify-center pointer-events-none p-4">
          <div className="bg-white/95 border border-amber-300 text-slate-800 rounded-xl shadow-lg px-5 py-4 max-w-sm text-center pointer-events-auto">
            <div className="inline-flex items-center justify-center w-9 h-9 rounded-full bg-amber-100 text-amber-700 mb-2">
              <MapIcon size={18} />
            </div>
            <p className="text-xs font-bold text-slate-900">
              {historicalData.empty_message || EMPTY_SAVED_MAP_MESSAGE}
            </p>
            <p className="text-[11px] text-slate-500 mt-1">
              Periode: {periodLabel || periodId}
            </p>
          </div>
        </div>
      )}

      {/* Bottom Floating Metadata & Legend Pill when viewing saved FINAL warning map */}
      {mapViewMode === 'warning_map' && !historicalLoading && activeSavedMeta && (
        <div className="absolute bottom-3 left-3 right-3 z-[450] pointer-events-none flex flex-wrap items-end justify-between gap-2">
          <div className="map-bottom-pill ds-lens bg-white/95 backdrop-blur-xs border border-slate-300 rounded-lg shadow-md px-3 py-1.5 text-[11px] text-slate-700 pointer-events-auto">
            <strong className="text-slate-900">
              Peta Final {activeSavedMeta.hazard_type}
            </strong>
            <span className="mx-1.5 text-slate-400">&bull;</span>
            <span className="font-mono">{formatPopupTimestampWib(activeSavedMeta.saved_at)}</span>
          </div>

          <div className="map-bottom-pill ds-lens bg-white/95 backdrop-blur-xs border border-slate-300 rounded-lg shadow-md px-2.5 py-1.5 flex items-center gap-2.5 text-[10px] font-semibold text-slate-700 pointer-events-auto">
            <span className="inline-flex items-center gap-1"><span className="w-2.5 h-2.5 rounded-xs" style={{ backgroundColor: '#FF0000' }} />Awas</span>
            <span className="inline-flex items-center gap-1"><span className="w-2.5 h-2.5 rounded-xs" style={{ backgroundColor: '#E69138' }} />Siaga</span>
            <span className="inline-flex items-center gap-1"><span className="w-2.5 h-2.5 rounded-xs" style={{ backgroundColor: '#FFFF00', border: '1px solid #cbd5e1' }} />Waspada</span>
            <span className="inline-flex items-center gap-1"><span className="w-2.5 h-2.5 rounded-xs" style={{ backgroundColor: '#33FF00' }} />Aman</span>
            <span className="inline-flex items-center gap-1"><span className="w-2.5 h-2.5 rounded-xs" style={{ backgroundColor: '#94A3B8' }} />Data Kurang</span>
          </div>
        </div>
      )}
    </div>
  );
}
