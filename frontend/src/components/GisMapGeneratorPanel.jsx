import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import {
  AlertTriangle,
  Archive,
  Check,
  ChevronLeft,
  ChevronRight,
  Download,
  Eye,
  Image as ImageIcon,
  Layers,
  Loader2,
  Map as MapIcon,
} from 'lucide-react';
import { API_ENDPOINTS, authFetch } from '../config';
import { buildDescendingYears, getCurrentDatePartsWib } from '../utils/wibTime';
import DateRangeCalendarPicker, { expandIsoDateRange } from './DateRangeCalendarPicker';

const MONTHS_ID = [
  { value: 1, label: 'Januari' },
  { value: 2, label: 'Februari' },
  { value: 3, label: 'Maret' },
  { value: 4, label: 'April' },
  { value: 5, label: 'Mei' },
  { value: 6, label: 'Juni' },
  { value: 7, label: 'Juli' },
  { value: 8, label: 'Agustus' },
  { value: 9, label: 'September' },
  { value: 10, label: 'Oktober' },
  { value: 11, label: 'November' },
  { value: 12, label: 'Desember' },
];

const DASARIANS = [
  { value: 1, label: 'Dasarian I (1–10)' },
  { value: 2, label: 'Dasarian II (11–20)' },
  { value: 3, label: 'Dasarian III (21–Akhir)' },
];

const MAP_PRODUCTS = [
  {
    id: 'HARIAN_BINTAN',
    label: 'CH Harian Bintan',
    layouts: ['BINTAN'],
  },
  {
    id: 'KUMULATIF_BINTAN',
    label: 'CH Kumulatif Bintan',
    layouts: ['BINTAN'],
  },
  {
    id: 'DASARIAN_CH_SH',
    label: 'CH & SH Dasarian',
    layouts: ['KEPRI', 'PULAU', 'BINTAN'],
  },
  {
    id: 'HTH_DASARIAN',
    label: 'Monitoring HTH',
    layouts: ['KEPRI', 'PULAU', 'BINTAN'],
  },
  {
    id: 'BULANAN',
    label: 'Peta Bulanan (CH/SH/HH/SPI)',
    layouts: ['KEPRI', 'PULAU', 'BINTAN'],
  },
];

const DASARIAN_PARAM_OPTIONS = [
  { id: 'CH', label: 'Curah Hujan (CH)', shortLabel: 'CH' },
  { id: 'SH', label: 'Sifat Hujan (SH)', shortLabel: 'SH' },
];

const BULANAN_PARAM_OPTIONS = [
  { id: 'CH', label: 'CH', shortLabel: 'CH' },
  { id: 'SH', label: 'SH', shortLabel: 'SH' },
  { id: 'HH', label: 'Hari Hujan', shortLabel: 'Hari Hujan' },
  { id: 'SPI', label: 'SPI', shortLabel: 'SPI' },
];

const LAYOUT_LABELS = {
  KEPRI: 'Kepri Penuh (Inset Anambas & Natuna)',
  PULAU: 'Per Pulau (Grid 3×2)',
  BINTAN: 'Pulau Bintan & Tanjungpinang',
};

function defaultDateShift(baseIso, deltaDays) {
  const dt = baseIso ? new Date(`${baseIso}T00:00:00`) : new Date();
  if (Number.isNaN(dt.getTime())) return '';
  dt.setDate(dt.getDate() + deltaDays);
  const y = dt.getFullYear();
  const m = String(dt.getMonth() + 1).padStart(2, '0');
  const d = String(dt.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

export default function GisMapGeneratorPanel({
  defaultYear,
  defaultMonth,
  defaultDasarian,
  defaultDate,
  presetTrigger,
}) {
  const initialDate = defaultDate || defaultDateShift(null, 0);

  const wibNow = useMemo(() => getCurrentDatePartsWib(), []);
  const [mapFamily, setMapFamily] = useState('DASARIAN_CH_SH');
  const [year, setYear] = useState(defaultYear || wibNow.year);
  const [month, setMonth] = useState(defaultMonth || wibNow.month);
  const [dasarian, setDasarian] = useState(defaultDasarian || 1);

  // CH Harian Bintan single-date or range-block selection
  const [harianStartDate, setHarianStartDate] = useState(initialDate);
  const [harianEndDate, setHarianEndDate] = useState(initialDate);

  // CH Kumulatif Bintan start/end range
  const [startDate, setStartDate] = useState(() => defaultDateShift(defaultDate, -2));
  const [endDate, setEndDate] = useState(initialDate);

  const [mode, setMode] = useState('ANALISIS'); // 'ANALISIS' | 'PREDIKSI'
  const [selectedDasarianParams, setSelectedDasarianParams] = useState(['CH']);
  const [selectedBulananParams, setSelectedBulananParams] = useState(['CH']);
  const [spiScale, setSpiScale] = useState('SPI-1');
  const [vintageDate, setVintageDate] = useState('');
  const [forceExtreme, setForceExtreme] = useState(false);
  const [layout, setLayout] = useState('KEPRI');

  // Preview state supports 1 or N rendered maps cleanly
  const [previewItems, setPreviewItems] = useState([]);
  const [activePreviewIdx, setActivePreviewIdx] = useState(0);
  const [renderedSignature, setRenderedSignature] = useState('');
  const [previewProgress, setPreviewProgress] = useState('');
  const [previewLoading, setPreviewLoading] = useState(false);
  const [downloadingFmt, setDownloadingFmt] = useState('');
  const [errorMsg, setErrorMsg] = useState('');
  const [partialWarn, setPartialWarn] = useState('');

  const previewUrlsRef = useRef([]);

  const revokePreviewUrls = useCallback(() => {
    previewUrlsRef.current.forEach((u) => {
      try {
        URL.revokeObjectURL(u);
      } catch (_) {
        // ignore
      }
    });
    previewUrlsRef.current = [];
  }, []);

  useEffect(() => () => revokePreviewUrls(), [revokePreviewUrls]);

  const yearOptions = useMemo(
    () => buildDescendingYears({ minYear: 2024, futurePadding: 1 }),
    []
  );

  const activeProduct = useMemo(
    () => MAP_PRODUCTS.find((p) => p.id === mapFamily) || MAP_PRODUCTS[0],
    [mapFamily]
  );

  // Keep layout & mode valid when switching product family, and clear stale preview immediately
  const selectProductFamily = useCallback(
    (nextFamily) => {
      if (nextFamily !== mapFamily) {
        revokePreviewUrls();
        setPreviewItems([]);
        setActivePreviewIdx(0);
        setRenderedSignature('');
      }
      setMapFamily(nextFamily);
      setErrorMsg('');
      setPartialWarn('');
      if (nextFamily === 'HARIAN_BINTAN' || nextFamily === 'KUMULATIF_BINTAN') {
        setLayout('BINTAN');
        setMode('ANALISIS');
      } else if (nextFamily === 'HTH_DASARIAN') {
        setMode('ANALISIS');
      }
    },
    [mapFamily, revokePreviewUrls]
  );

  const toggleDasarianParam = useCallback((paramId) => {
    setSelectedDasarianParams((prev) => {
      if (prev.includes(paramId)) {
        if (prev.length <= 1) return prev; // Keep at least 1 selected
        return prev.filter((p) => p !== paramId);
      }
      const next = [...prev, paramId];
      return DASARIAN_PARAM_OPTIONS.map((o) => o.id).filter((id) => next.includes(id));
    });
  }, []);

  const toggleBulananParam = useCallback(
    (paramId) => {
      if (paramId === 'HH' && mode === 'PREDIKSI') return;
      setSelectedBulananParams((prev) => {
        if (prev.includes(paramId)) {
          if (prev.length <= 1) return prev; // Keep at least 1 selected
          return prev.filter((p) => p !== paramId);
        }
        const next = [...prev, paramId];
        return BULANAN_PARAM_OPTIONS.map((o) => o.id).filter((id) => next.includes(id));
      });
    },
    [mode]
  );

  const handleModeChange = useCallback((nextMode) => {
    setMode(nextMode);
    if (nextMode === 'PREDIKSI') {
      // Hari Hujan is only available in Analisis (Obs) mode; auto-remove cleanly
      setSelectedBulananParams((prev) => {
        const filtered = prev.filter((p) => p !== 'HH');
        return filtered.length > 0 ? filtered : ['CH'];
      });
    }
  }, []);

  // Build list of active map request descriptors (1 for single selection, N for multi-select / date-range)
  const buildActiveMapItems = useCallback(
    (overrides = {}) => {
      const fam = overrides.map_family || mapFamily;
      const effLayout =
        overrides.layout ||
        (fam === 'HARIAN_BINTAN' || fam === 'KUMULATIF_BINTAN' ? 'BINTAN' : layout);
      const effMode = overrides.mode || mode;
      const effYear = overrides.year ?? year;
      const effMonth = overrides.month ?? month;
      const effDasarian = overrides.dasarian ?? dasarian;
      const effVintage = overrides.vintage_date ?? vintageDate;
      const effSpiScale = overrides.spi_scale ?? spiScale;
      const effForceExtreme = overrides.force_extreme ?? forceExtreme;

      if (fam === 'HARIAN_BINTAN') {
        const dates = overrides.date
          ? [overrides.date]
          : expandIsoDateRange(harianStartDate, harianEndDate, 31);
        return dates.map((d) => {
          const payload = {
            map_family: 'HARIAN_BINTAN',
            layout: 'BINTAN',
            layer: 'CH',
            mode: 'ANALISIS',
            date: d,
            force_extreme: Boolean(effForceExtreme),
          };
          return {
            key: `HARIAN_${d}`,
            label: d,
            payload,
          };
        });
      }

      if (fam === 'KUMULATIF_BINTAN') {
        const sD = overrides.start_date ?? startDate;
        const eD = overrides.end_date ?? endDate;
        return [
          {
            key: `KUM_${sD}_${eD}`,
            label: `${sD} s.d. ${eD}`,
            payload: {
              map_family: 'KUMULATIF_BINTAN',
              layout: 'BINTAN',
              layer: 'CH',
              mode: 'ANALISIS',
              start_date: sD,
              end_date: eD,
              force_extreme: Boolean(effForceExtreme),
            },
          },
        ];
      }

      if (fam === 'HTH_DASARIAN') {
        return [
          {
            key: `HTH_${effYear}_${effMonth}_${effDasarian}`,
            label: 'Monitoring HTH',
            payload: {
              map_family: 'HTH_DASARIAN',
              layout: effLayout,
              layer: 'HTH',
              mode: 'ANALISIS',
              year: effYear,
              month: effMonth,
              dasarian: effDasarian,
            },
          },
        ];
      }

      if (fam === 'DASARIAN_CH_SH') {
        const layers = overrides.layer ? [overrides.layer] : selectedDasarianParams;
        return layers.map((lyr) => {
          const payload = {
            map_family: 'DASARIAN_CH_SH',
            layout: effLayout,
            layer: lyr,
            mode: effMode,
            year: effYear,
            month: effMonth,
            dasarian: effDasarian,
          };
          if (effMode === 'PREDIKSI' && effVintage) {
            payload.vintage_date = effVintage;
          }
          return {
            key: `DAS_${lyr}_${effMode}`,
            label: lyr === 'CH' ? 'Curah Hujan (CH)' : 'Sifat Hujan (SH)',
            payload,
          };
        });
      }

      if (fam === 'BULANAN') {
        const rawLayers = overrides.layer ? [overrides.layer] : selectedBulananParams;
        const effLayers =
          effMode === 'PREDIKSI'
            ? rawLayers.filter((l) => l !== 'HH')
            : rawLayers;
        const safeLayers = effLayers.length > 0 ? effLayers : ['CH'];
        return safeLayers.map((lyr) => {
          const itemMode = lyr === 'HH' ? 'ANALISIS' : effMode;
          const payload = {
            map_family: 'BULANAN',
            layout: effLayout,
            layer: lyr,
            mode: itemMode,
            year: effYear,
            month: effMonth,
          };
          if (lyr === 'SPI') payload.spi_scale = effSpiScale;
          if (itemMode === 'PREDIKSI' && effVintage) payload.vintage_date = effVintage;
          const labelMap = {
            CH: 'Curah Hujan (CH)',
            SH: 'Sifat Hujan (SH)',
            HH: 'Hari Hujan',
            SPI: `Indeks ${effSpiScale}`,
          };
          return {
            key: `BUL_${lyr}_${itemMode}_${effSpiScale}`,
            label: labelMap[lyr] || lyr,
            payload,
          };
        });
      }

      return [];
    },
    [
      mapFamily,
      layout,
      mode,
      year,
      month,
      dasarian,
      vintageDate,
      spiScale,
      forceExtreme,
      harianStartDate,
      harianEndDate,
      startDate,
      endDate,
      selectedDasarianParams,
      selectedBulananParams,
    ]
  );

  const activeMapItems = useMemo(() => buildActiveMapItems(), [buildActiveMapItems]);
  const activeParamsSignature = useMemo(
    () => JSON.stringify(activeMapItems.map((it) => it.payload)),
    [activeMapItems]
  );
  const batchCount = activeMapItems.length;
  const isBatchMode = batchCount > 1;
  const isPreviewStale =
    previewItems.length > 0 &&
    Boolean(renderedSignature) &&
    renderedSignature !== activeParamsSignature;

  const toQueryParams = (payload, outputFormat) => {
    const q = { ...payload, output_format: outputFormat };
    if (q.force_extreme) q.force_extreme = 'true';
    else delete q.force_extreme;
    return q;
  };

  const runPreview = useCallback(
    async (overrides = {}) => {
      const items = buildActiveMapItems(overrides);
      if (!items.length) return;

      setPreviewLoading(true);
      setErrorMsg('');
      setPartialWarn('');
      setPreviewProgress(
        items.length > 1 ? `Memproses 1 dari ${items.length} peta...` : 'Merender peta 150 DPI...'
      );

      const rendered = [];
      const failedLabels = [];
      const newUrls = [];

      try {
        for (let i = 0; i < items.length; i += 1) {
          const item = items[i];
          if (items.length > 1) {
            setPreviewProgress(`Memproses peta ${i + 1} dari ${items.length} (${item.label})...`);
          }
          const url = API_ENDPOINTS.GIS_MAPS_GENERATE(toQueryParams(item.payload, 'JPG'));
          const res = await authFetch(url);
          if (!res.ok) {
            const errJson = await res.json().catch(() => ({}));
            const msg = errJson.detail || `HTTP ${res.status}`;
            if (items.length === 1) {
              throw new Error(msg);
            }
            failedLabels.push(`${item.label} (${msg})`);
            continue;
          }
          const disp = res.headers.get('Content-Disposition') || '';
          const fnMatch = disp.match(/filename="?([^"]+)"?/i);
          const fname = fnMatch ? fnMatch[1] : `peta_${i + 1}.jpg`;
          const isExtremeHdr = res.headers.get('X-GIS-Is-Extreme') === 'true';
          const stationsHdr = res.headers.get('X-GIS-Stations-Used') || '';
          const blob = await res.blob();
          const objUrl = URL.createObjectURL(blob);
          newUrls.push(objUrl);

          rendered.push({
            key: item.key,
            label: item.label,
            filename: fname,
            url: objUrl,
            sizeKb: Math.round(blob.size / 1024),
            isExtreme: isExtremeHdr,
            stationsUsed: stationsHdr,
            layout: item.payload.layout,
          });
        }

        if (rendered.length === 0) {
          throw new Error(
            failedLabels.length > 0
              ? `Tidak ada peta yang dapat dirender: ${failedLabels[0]}`
              : 'Gagal merender pratinjau peta GIS'
          );
        }

        revokePreviewUrls();
        previewUrlsRef.current = newUrls;
        setPreviewItems(rendered);
        setActivePreviewIdx(0);
        setRenderedSignature(JSON.stringify(items.map((it) => it.payload)));

        if (failedLabels.length > 0) {
          setPartialWarn(
            `${rendered.length} dari ${items.length} peta berhasil dirender. Dilewati: ${failedLabels.slice(0, 3).join('; ')}${
              failedLabels.length > 3 ? ` (+${failedLabels.length - 3} lainnya)` : ''
            }`
          );
        }
      } catch (err) {
        newUrls.forEach((u) => {
          try {
            URL.revokeObjectURL(u);
          } catch (_) {
            // ignore
          }
        });
        setErrorMsg(err.message || 'Gagal merender pratinjau peta GIS');
      } finally {
        setPreviewLoading(false);
        setPreviewProgress('');
      }
    },
    [buildActiveMapItems, revokePreviewUrls]
  );

  const runDownload = useCallback(
    async (fmt) => {
      const items = buildActiveMapItems();
      if (!items.length) return;

      setDownloadingFmt(fmt);
      setErrorMsg('');
      try {
        let res;
        let fallbackName;

        if (items.length === 1) {
          // Single selection: 100% unchanged direct single JPG / GeoTIFF / ZIP endpoint
          const params = toQueryParams(items[0].payload, fmt);
          const url = API_ENDPOINTS.GIS_MAPS_GENERATE(params);
          res = await authFetch(url);
          fallbackName = `peta_gis_kepri.${fmt.toLowerCase()}`;
        } else {
          // Multi-selection / date-range batch download -> single .ZIP archive
          const batchFormat = fmt === 'JPG' ? 'jpg' : fmt === 'TIF' ? 'geotiff' : 'zip';
          res = await authFetch(API_ENDPOINTS.GIS_MAPS_BATCH_DOWNLOAD, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              items: items.map((it) => it.payload),
              format: batchFormat,
            }),
          });
          fallbackName = `batch_peta_gis_${items.length}.zip`;
        }

        if (!res.ok) {
          const errJson = await res.json().catch(() => ({}));
          throw new Error(errJson.detail || `Gagal mengunduh ${fmt} (HTTP ${res.status})`);
        }
        const disp = res.headers.get('Content-Disposition') || '';
        const fnMatch = disp.match(/filename="?([^"]+)"?/i);
        const fname = fnMatch ? fnMatch[1] : fallbackName;
        const blob = await res.blob();
        const objUrl = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = objUrl;
        a.download = fname;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        URL.revokeObjectURL(objUrl);
      } catch (err) {
        setErrorMsg(err.message || `Gagal mengunduh file ${fmt}`);
      } finally {
        setDownloadingFmt('');
      }
    },
    [buildActiveMapItems]
  );

  const downloadSinglePreviewItem = useCallback((item) => {
    if (!item || !item.url) return;
    const a = document.createElement('a');
    a.href = item.url;
    a.download = item.filename || 'peta_bmkg_kepri.jpg';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
  }, []);

  // Handle preset trigger from Sub-Tab 1 Extreme Daily Alert Banner ("Buat Peta Ekstrem Sekarang")
  const lastHandledNonceRef = useRef(null);
  useEffect(() => {
    if (!presetTrigger || !presetTrigger.nonce) return;
    if (lastHandledNonceRef.current === presetTrigger.nonce) return;
    lastHandledNonceRef.current = presetTrigger.nonce;

    const targetFamily = presetTrigger.mapFamily || 'HARIAN_BINTAN';
    const targetDate = presetTrigger.date || harianStartDate;
    const targetExtreme = Boolean(presetTrigger.forceExtreme);

    setMapFamily(targetFamily);
    setLayout('BINTAN');
    setMode('ANALISIS');
    setHarianStartDate(targetDate);
    setHarianEndDate(targetDate);
    setForceExtreme(targetExtreme);

    runPreview({
      map_family: targetFamily,
      layout: 'BINTAN',
      layer: 'CH',
      mode: 'ANALISIS',
      date: targetDate,
      force_extreme: targetExtreme,
    });
  }, [presetTrigger, harianStartDate, runPreview]);

  const showModeSelector = mapFamily === 'DASARIAN_CH_SH' || mapFamily === 'BULANAN';
  const showSpiScale = mapFamily === 'BULANAN' && selectedBulananParams.includes('SPI');
  const activePreview = previewItems[activePreviewIdx] || previewItems[0] || null;

  return (
    <section className="sop-panel gis-panel">
      <div className="sop-panel-head">
        <div>
          <h3>Pemetaan Otomatis (GIS)</h3>
        </div>
      </div>

      {/* Product Selector Pills */}
      <div className="gis-product-pills" role="radiogroup" aria-label="Pilih Produk Peta GIS">
        {MAP_PRODUCTS.map((prod) => (
          <button
            key={prod.id}
            type="button"
            className={`gis-product-pill ${mapFamily === prod.id ? 'active' : ''}`}
            onClick={() => selectProductFamily(prod.id)}
          >
            <div className="gis-pill-title">{prod.label}</div>
          </button>
        ))}
      </div>

      {/* Contextual Controls Bar */}
      <div className="gis-controls-card">
        <div className="sop-control-row">
          {/* Date Controls */}
          {mapFamily === 'HARIAN_BINTAN' && (
            <>
              <DateRangeCalendarPicker
                startDate={harianStartDate}
                endDate={harianEndDate}
                onChange={(s, e) => {
                  setHarianStartDate(s);
                  setHarianEndDate(e);
                }}
                maxDays={31}
                label="Tanggal Hujan"
              />
              <label className="gis-checkbox-label">
                <input
                  type="checkbox"
                  checked={forceExtreme}
                  onChange={(e) => setForceExtreme(e.target.checked)}
                />
                <span>Mode Hujan Ekstrem</span>
              </label>
            </>
          )}

          {mapFamily === 'KUMULATIF_BINTAN' && (
            <>
              <label className="sop-inline-label">
                <span>Dari:</span>
                <input
                  type="date"
                  className="sop-input"
                  value={startDate}
                  onChange={(e) => setStartDate(e.target.value)}
                />
              </label>
              <label className="sop-inline-label">
                <span>Sampai:</span>
                <input
                  type="date"
                  className="sop-input"
                  value={endDate}
                  onChange={(e) => setEndDate(e.target.value)}
                />
              </label>
              <label className="gis-checkbox-label">
                <input
                  type="checkbox"
                  checked={forceExtreme}
                  onChange={(e) => setForceExtreme(e.target.checked)}
                />
                <span>Mode Hujan Ekstrem</span>
              </label>
            </>
          )}

          {(mapFamily === 'DASARIAN_CH_SH' ||
            mapFamily === 'HTH_DASARIAN' ||
            mapFamily === 'BULANAN') && (
            <>
              <select
                className="sop-select"
                value={year}
                onChange={(e) => setYear(Number(e.target.value))}
                aria-label="Tahun Peta"
              >
                {yearOptions.map((y) => (
                  <option key={y} value={y}>{y}</option>
                ))}
              </select>
              <select
                className="sop-select"
                value={month}
                onChange={(e) => setMonth(Number(e.target.value))}
                aria-label="Bulan Peta"
              >
                {MONTHS_ID.map((m) => (
                  <option key={m.value} value={m.value}>{m.label}</option>
                ))}
              </select>
              {(mapFamily === 'DASARIAN_CH_SH' || mapFamily === 'HTH_DASARIAN') && (
                <select
                  className="sop-select"
                  value={dasarian}
                  onChange={(e) => setDasarian(Number(e.target.value))}
                  aria-label="Dasarian Peta"
                >
                  {DASARIANS.map((d) => (
                    <option key={d.value} value={d.value}>{d.label}</option>
                  ))}
                </select>
              )}
            </>
          )}

          {/* Multi-Select Parameter Toggles for Dasarian & Bulanan */}
          {mapFamily === 'DASARIAN_CH_SH' && (
            <div className="gis-multi-group" role="group" aria-label="Pilih Parameter Dasarian (Bisa Multi-Pilih)">
              {DASARIAN_PARAM_OPTIONS.map((item) => {
                const isSelected = selectedDasarianParams.includes(item.id);
                return (
                  <button
                    key={item.id}
                    type="button"
                    aria-pressed={isSelected}
                    className={`gis-multi-pill ${isSelected ? 'active' : ''}`}
                    onClick={() => toggleDasarianParam(item.id)}
                    title="Klik untuk memilih satu atau kedua parameter sekaligus"
                  >
                    {isSelected && <Check size={12} className="gis-multi-check" />}
                    <span>{item.label}</span>
                  </button>
                );
              })}
            </div>
          )}

          {mapFamily === 'BULANAN' && (
            <div className="gis-multi-group" role="group" aria-label="Pilih Parameter Bulanan (Bisa Multi-Pilih)">
              {BULANAN_PARAM_OPTIONS.map((item) => {
                const isDisabled = item.id === 'HH' && mode === 'PREDIKSI';
                const isSelected = !isDisabled && selectedBulananParams.includes(item.id);
                return (
                  <button
                    key={item.id}
                    type="button"
                    aria-pressed={isSelected}
                    disabled={isDisabled}
                    className={`gis-multi-pill ${isSelected ? 'active' : ''}`}
                    onClick={() => toggleBulananParam(item.id)}
                    title={
                      isDisabled
                        ? 'Hari Hujan hanya tersedia pada mode Analisis (Observasi)'
                        : 'Klik untuk memilih satu atau beberapa parameter sekaligus'
                    }
                  >
                    {isSelected && <Check size={12} className="gis-multi-check" />}
                    <span>{item.label}</span>
                  </button>
                );
              })}
            </div>
          )}

          {showSpiScale && (
            <select
              className="sop-select"
              value={spiScale}
              onChange={(e) => setSpiScale(e.target.value)}
              aria-label="Skala SPI"
            >
              <option value="SPI-1">SPI-1 Bulanan</option>
              <option value="SPI-3">SPI-3 Bulanan</option>
            </select>
          )}

          {/* Analisis vs Prediksi */}
          {showModeSelector && (
            <div className="sop-seg-group">
              <button
                type="button"
                className={`sop-seg-btn ${mode === 'ANALISIS' ? 'active' : ''}`}
                onClick={() => handleModeChange('ANALISIS')}
              >
                Analisis (Obs)
              </button>
              <button
                type="button"
                className={`sop-seg-btn ${mode === 'PREDIKSI' ? 'active' : ''}`}
                onClick={() => handleModeChange('PREDIKSI')}
              >
                Prediksi (ECMWF)
              </button>
            </div>
          )}

          {showModeSelector && mode === 'PREDIKSI' && (
            <input
              type="text"
              className="sop-input font-mono"
              placeholder="Vintage opsional (YYYY-MM-DD)"
              value={vintageDate}
              onChange={(e) => setVintageDate(e.target.value)}
              style={{ width: 205 }}
            />
          )}
        </div>

        {/* Layout Selector + Actions */}
        <div className="gis-action-bar">
          <div className="sop-control-row">
            <span className="sop-inline-label">
              <Layers size={14} />
              <span>Tata Letak:</span>
            </span>
            <div className="sop-seg-group">
              {activeProduct.layouts.map((lay) => (
                <button
                  key={lay}
                  type="button"
                  className={`sop-seg-btn ${layout === lay ? 'active' : ''}`}
                  onClick={() => setLayout(lay)}
                  title={LAYOUT_LABELS[lay]}
                >
                  {lay === 'KEPRI' ? 'Kepri' : lay === 'PULAU' ? 'Per Pulau' : 'Pulau Bintan'}
                </button>
              ))}
            </div>
          </div>

          <div className="sop-control-row">
            <button
              type="button"
              className="sop-btn-primary"
              disabled={previewLoading}
              onClick={() => runPreview()}
            >
              {previewLoading ? <Loader2 size={14} className="gis-spin" /> : <Eye size={14} />}
              <span>
                {previewLoading
                  ? previewProgress || 'Merender peta...'
                  : isBatchMode
                  ? `Pratinjau Peta (${batchCount})`
                  : 'Pratinjau Peta'}
              </span>
            </button>

            <button
              type="button"
              className="sop-btn-secondary"
              disabled={Boolean(downloadingFmt)}
              onClick={() => runDownload('JPG')}
            >
              <ImageIcon size={14} />
              <span>
                {downloadingFmt === 'JPG'
                  ? 'Mengunduh...'
                  : isBatchMode
                  ? `Unduh JPG (${batchCount})`
                  : 'Unduh JPG'}
              </span>
            </button>

            <button
              type="button"
              className="sop-btn-secondary"
              disabled={Boolean(downloadingFmt)}
              onClick={() => runDownload('TIF')}
            >
              <Download size={14} />
              <span>
                {downloadingFmt === 'TIF'
                  ? 'Mengunduh...'
                  : isBatchMode
                  ? `Unduh GeoTIFF (${batchCount})`
                  : 'Unduh GeoTIFF (8-Bit)'}
              </span>
            </button>

            <button
              type="button"
              className="sop-btn-secondary"
              disabled={Boolean(downloadingFmt)}
              onClick={() => runDownload('ZIP')}
              title={
                isBatchMode
                  ? `Unduh seluruh ${batchCount} peta (JPG + GeoTIFF) dalam 1 arsip ZIP`
                  : 'Bundel seluruh tata letak JPG (150 DPI) + GeoTIFF 8-bit dalam 1 arsip ZIP'
              }
            >
              <Archive size={14} />
              <span>
                {downloadingFmt === 'ZIP'
                  ? 'Membungkus ZIP...'
                  : isBatchMode
                  ? `Unduh Paket Lengkap (${batchCount})`
                  : 'Unduh Paket Lengkap (.ZIP)'}
              </span>
            </button>
          </div>
        </div>
      </div>

      {errorMsg && (
        <div className="sop-error-banner" role="alert">
          <AlertTriangle size={15} />
          <span>{errorMsg}</span>
        </div>
      )}

      {partialWarn && !errorMsg && (
        <div className="sop-email-hint" role="status">
          {partialWarn}
        </div>
      )}

      {/* Live 150 DPI Map Preview Area */}
      <div className="gis-preview-box">
        <div className="gis-preview-head">
          <div className="gis-preview-title">
            <MapIcon size={15} />
            <span>
              Pratinjau Peta
              {previewItems.length > 1 ? ` (${activePreviewIdx + 1} / ${previewItems.length})` : ''}
            </span>
            {activePreview?.filename && !isPreviewStale && (
              <span className="gis-preview-fname font-mono">{activePreview.filename}</span>
            )}
            {isPreviewStale && (
              <span className="gis-preview-stale-badge">Parameter berubah</span>
            )}
          </div>
          {activePreview && !isPreviewStale && (
            <div className="gis-preview-meta font-mono">
              <span>Layout: {activePreview.layout}</span>
              {activePreview.stationsUsed && <span>• {activePreview.stationsUsed} Pos</span>}
              <span>• {activePreview.sizeKb} KB</span>
              {activePreview.isExtreme && (
                <span className="sop-badge sop-badge-danger">EKSTREM &gt;150 mm</span>
              )}
              {previewItems.length > 1 && (
                <button
                  type="button"
                  className="gis-single-dl-btn"
                  onClick={() => downloadSinglePreviewItem(activePreview)}
                  title="Unduh peta yang sedang ditampilkan ini"
                >
                  <Download size={12} />
                  <span>Unduh JPG Ini</span>
                </button>
              )}
            </div>
          )}
        </div>

        {/* Multi-Map Switcher Bar (shown only when > 1 maps are rendered) */}
        {!previewLoading && previewItems.length > 1 && (
          <div className="gis-batch-switcher" role="tablist" aria-label="Pilih Pratinjau Peta">
            <button
              type="button"
              className="gis-batch-nav-btn"
              disabled={activePreviewIdx <= 0}
              onClick={() => setActivePreviewIdx((idx) => Math.max(0, idx - 1))}
              aria-label="Peta sebelumnya"
            >
              <ChevronLeft size={14} />
            </button>
            <div className="gis-batch-pills">
              {previewItems.map((item, idx) => (
                <button
                  key={item.key}
                  type="button"
                  role="tab"
                  aria-selected={idx === activePreviewIdx}
                  className={`gis-batch-pill ${idx === activePreviewIdx ? 'active' : ''}`}
                  onClick={() => setActivePreviewIdx(idx)}
                >
                  <span>{item.label}</span>
                  {item.isExtreme && <span className="gis-batch-ext-dot" title="Ekstrem >150 mm" />}
                </button>
              ))}
            </div>
            <button
              type="button"
              className="gis-batch-nav-btn"
              disabled={activePreviewIdx >= previewItems.length - 1}
              onClick={() => setActivePreviewIdx((idx) => Math.min(previewItems.length - 1, idx + 1))}
              aria-label="Peta berikutnya"
            >
              <ChevronRight size={14} />
            </button>
          </div>
        )}

        <div className="gis-preview-canvas">
          {previewLoading && (
            <div className="gis-preview-placeholder">
              <Loader2 size={26} className="gis-spin" />
              <div>{previewProgress || 'Memproses dan merender peta...'}</div>
            </div>
          )}

          {!previewLoading && !activePreview && (
            <div className="gis-preview-placeholder">
              <MapIcon size={28} />
              <div>
                Pilih produk peta, periode, dan tata letak di atas lalu klik <strong>Pratinjau Peta</strong>.
              </div>
            </div>
          )}

          {!previewLoading && activePreview && (
            <div className="gis-preview-stage">
              <img
                src={activePreview.url}
                alt={activePreview.filename || 'Pratinjau Peta GIS BMKG Kepri'}
                className={`gis-preview-img ${isPreviewStale ? 'gis-preview-img-stale' : ''}`}
              />
              {isPreviewStale && (
                <div className="gis-stale-overlay" role="status" aria-live="polite">
                  <div className="gis-stale-banner">
                    <AlertTriangle size={18} className="gis-stale-icon" />
                    <span>
                      Parameter telah berubah — klik &ldquo;Pratinjau Peta&rdquo; untuk memperbarui pratinjau.
                    </span>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
