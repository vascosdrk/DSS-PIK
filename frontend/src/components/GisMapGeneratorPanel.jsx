import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import {
  AlertTriangle,
  Archive,
  Download,
  Eye,
  Image as ImageIcon,
  Layers,
  Loader2,
  Map as MapIcon,
} from 'lucide-react';
import { API_ENDPOINTS, authFetch } from '../config';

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
    sub: '0.00015° • Variable 12 • 18 Pos Manual Bintan • 6 Kelas',
    layouts: ['BINTAN'],
  },
  {
    id: 'KUMULATIF_BINTAN',
    label: 'CH Kumulatif Bintan',
    sub: '0.0005° • Variable 12 • 18 Pos Manual Bintan • Rentang Tanggal',
    layouts: ['BINTAN'],
  },
  {
    id: 'DASARIAN_CH_SH',
    label: 'CH & SH Dasarian',
    sub: '0.001° • Analisis 57 Pos (52 Manual + 5 ARG) • Normal SH 52 Pos Lengkap',
    layouts: ['KEPRI', 'PULAU', 'BINTAN'],
  },
  {
    id: 'HTH_DASARIAN',
    label: 'Monitoring HTH',
    sub: '0.001° • Peta Titik 57 Pos (52 Manual + 5 ARG) + GeoTIFF 7 Kelas',
    layouts: ['KEPRI', 'PULAU', 'BINTAN'],
  },
  {
    id: 'BULANAN',
    label: 'Peta Bulanan (CH/SH/HH/SPI)',
    sub: '0.0015° • Analisis CH/SH/HH 57 Pos • Normal SH & Prediksi/SPI 52 Pos',
    layouts: ['KEPRI', 'PULAU', 'BINTAN'],
  },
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
  const [mapFamily, setMapFamily] = useState('DASARIAN_CH_SH');
  const [year, setYear] = useState(defaultYear || new Date().getFullYear());
  const [month, setMonth] = useState(defaultMonth || new Date().getMonth() + 1);
  const [dasarian, setDasarian] = useState(defaultDasarian || 1);
  const [dateStr, setDateStr] = useState(defaultDate || defaultDateShift(null, 0));
  const [startDate, setStartDate] = useState(() => defaultDateShift(defaultDate, -2));
  const [endDate, setEndDate] = useState(defaultDate || defaultDateShift(null, 0));

  const [mode, setMode] = useState('ANALISIS'); // 'ANALISIS' | 'PREDIKSI'
  const [layer, setLayer] = useState('CH'); // 'CH' | 'SH' | 'HTH' | 'HH' | 'SPI'
  const [spiScale, setSpiScale] = useState('SPI-1');
  const [vintageDate, setVintageDate] = useState('');
  const [forceExtreme, setForceExtreme] = useState(false);
  const [layout, setLayout] = useState('KEPRI');

  const [previewUrl, setPreviewUrl] = useState('');
  const [previewFilename, setPreviewFilename] = useState('');
  const [previewMeta, setPreviewMeta] = useState(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [downloadingFmt, setDownloadingFmt] = useState('');
  const [errorMsg, setErrorMsg] = useState('');

  const previewUrlRef = useRef('');

  const yearOptions = useMemo(() => {
    const out = [];
    for (let y = 2024; y <= 2028; y += 1) out.push(y);
    return out;
  }, []);

  const activeProduct = useMemo(
    () => MAP_PRODUCTS.find((p) => p.id === mapFamily) || MAP_PRODUCTS[0],
    [mapFamily]
  );

  // Revoke object URL on unmount
  useEffect(() => {
    return () => {
      if (previewUrlRef.current) {
        URL.revokeObjectURL(previewUrlRef.current);
      }
    };
  }, []);

  // Keep layout & layer valid when switching product family
  const selectProductFamily = useCallback((nextFamily) => {
    setMapFamily(nextFamily);
    setErrorMsg('');
    if (nextFamily === 'HARIAN_BINTAN' || nextFamily === 'KUMULATIF_BINTAN') {
      setLayout('BINTAN');
      setLayer('CH');
      setMode('ANALISIS');
    } else if (nextFamily === 'HTH_DASARIAN') {
      setLayer('HTH');
      setMode('ANALISIS');
    } else if (nextFamily === 'DASARIAN_CH_SH') {
      setLayer((prev) => (prev === 'SH' ? 'SH' : 'CH'));
    } else if (nextFamily === 'BULANAN') {
      setLayer((prev) => (['CH', 'SH', 'HH', 'SPI'].includes(prev) ? prev : 'CH'));
    }
  }, []);

  const buildRequestParams = useCallback(
    (overrides = {}) => {
      const fam = overrides.map_family || mapFamily;
      const effLayer =
        overrides.layer ||
        (fam === 'HTH_DASARIAN'
          ? 'HTH'
          : fam === 'HARIAN_BINTAN' || fam === 'KUMULATIF_BINTAN'
          ? 'CH'
          : layer);
      const effMode =
        overrides.mode ||
        (fam === 'DASARIAN_CH_SH' || (fam === 'BULANAN' && effLayer !== 'HH') ? mode : 'ANALISIS');
      const effLayout =
        overrides.layout ||
        (fam === 'HARIAN_BINTAN' || fam === 'KUMULATIF_BINTAN' ? 'BINTAN' : layout);

      const params = {
        map_family: fam,
        output_format: overrides.output_format || 'JPG',
        layout: effLayout,
        layer: effLayer,
        mode: effMode,
      };

      if (fam === 'HARIAN_BINTAN') {
        params.date = overrides.date ?? dateStr;
        if (overrides.force_extreme ?? forceExtreme) params.force_extreme = 'true';
      } else if (fam === 'KUMULATIF_BINTAN') {
        params.start_date = overrides.start_date ?? startDate;
        params.end_date = overrides.end_date ?? endDate;
        if (overrides.force_extreme ?? forceExtreme) params.force_extreme = 'true';
      } else if (fam === 'DASARIAN_CH_SH' || fam === 'HTH_DASARIAN') {
        params.year = overrides.year ?? year;
        params.month = overrides.month ?? month;
        params.dasarian = overrides.dasarian ?? dasarian;
        if (effMode === 'PREDIKSI' && (overrides.vintage_date ?? vintageDate)) {
          params.vintage_date = overrides.vintage_date ?? vintageDate;
        }
      } else if (fam === 'BULANAN') {
        params.year = overrides.year ?? year;
        params.month = overrides.month ?? month;
        if (effLayer === 'SPI') params.spi_scale = overrides.spi_scale ?? spiScale;
        if (effMode === 'PREDIKSI' && (overrides.vintage_date ?? vintageDate)) {
          params.vintage_date = overrides.vintage_date ?? vintageDate;
        }
      }
      return params;
    },
    [mapFamily, layer, mode, layout, dateStr, forceExtreme, startDate, endDate, year, month, dasarian, vintageDate, spiScale]
  );

  const runPreview = useCallback(
    async (overrides = {}) => {
      setPreviewLoading(true);
      setErrorMsg('');
      try {
        const params = buildRequestParams({ ...overrides, output_format: 'JPG' });
        const url = API_ENDPOINTS.GIS_MAPS_GENERATE(params);
        const res = await authFetch(url);
        if (!res.ok) {
          const errJson = await res.json().catch(() => ({}));
          throw new Error(errJson.detail || `Gagal merender peta (HTTP ${res.status})`);
        }
        const disp = res.headers.get('Content-Disposition') || '';
        const fnMatch = disp.match(/filename="?([^"]+)"?/i);
        const fname = fnMatch ? fnMatch[1] : 'peta_bmkg_kepri.jpg';
        const isExtremeHdr = res.headers.get('X-GIS-Is-Extreme') === 'true';
        const stationsHdr = res.headers.get('X-GIS-Stations-Used') || '';

        const blob = await res.blob();
        if (previewUrlRef.current) {
          URL.revokeObjectURL(previewUrlRef.current);
        }
        const objUrl = URL.createObjectURL(blob);
        previewUrlRef.current = objUrl;
        setPreviewUrl(objUrl);
        setPreviewFilename(fname);
        setPreviewMeta({
          sizeKb: Math.round(blob.size / 1024),
          isExtreme: isExtremeHdr,
          stationsUsed: stationsHdr,
          layout: params.layout,
        });
      } catch (err) {
        setErrorMsg(err.message || 'Gagal merender pratinjau peta GIS');
      } finally {
        setPreviewLoading(false);
      }
    },
    [buildRequestParams]
  );

  const runDownload = useCallback(
    async (fmt) => {
      setDownloadingFmt(fmt);
      setErrorMsg('');
      try {
        const params = buildRequestParams({ output_format: fmt });
        const url = API_ENDPOINTS.GIS_MAPS_GENERATE(params);
        const res = await authFetch(url);
        if (!res.ok) {
          const errJson = await res.json().catch(() => ({}));
          throw new Error(errJson.detail || `Gagal mengunduh ${fmt} (HTTP ${res.status})`);
        }
        const disp = res.headers.get('Content-Disposition') || '';
        const fnMatch = disp.match(/filename="?([^"]+)"?/i);
        const ext = fmt.toLowerCase();
        const fname = fnMatch ? fnMatch[1] : `peta_gis_kepri.${ext}`;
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
    [buildRequestParams]
  );

  // Handle preset trigger from Sub-Tab 1 Extreme Daily Alert Banner ("Buat Peta Ekstrem Sekarang")
  const lastHandledNonceRef = useRef(null);
  useEffect(() => {
    if (!presetTrigger || !presetTrigger.nonce) return;
    if (lastHandledNonceRef.current === presetTrigger.nonce) return;
    lastHandledNonceRef.current = presetTrigger.nonce;

    const targetFamily = presetTrigger.mapFamily || 'HARIAN_BINTAN';
    const targetDate = presetTrigger.date || dateStr;
    const targetExtreme = Boolean(presetTrigger.forceExtreme);

    setMapFamily(targetFamily);
    setLayout('BINTAN');
    setLayer('CH');
    setMode('ANALISIS');
    setDateStr(targetDate);
    setForceExtreme(targetExtreme);

    runPreview({
      map_family: targetFamily,
      layout: 'BINTAN',
      layer: 'CH',
      mode: 'ANALISIS',
      date: targetDate,
      force_extreme: targetExtreme,
    });
  }, [presetTrigger, dateStr, runPreview]);

  const showModeSelector =
    mapFamily === 'DASARIAN_CH_SH' || (mapFamily === 'BULANAN' && layer !== 'HH');

  return (
    <section className="sop-panel gis-panel">
      <div className="sop-panel-head">
        <div>
          <h3>Pemetaan Otomatis (GIS) — 150 DPI JPG &amp; 8-Bit GeoTIFF (Pure Python)</h3>
          <p className="sop-panel-sub">
            Pengganti otomatis 5 skrip ArcPy/MXD (IDW vektor land-mask, proyeksi EPSG:4326, kompresi DEFLATE tanpa file sidecar).
          </p>
        </div>
        <div className="gis-engine-badges">
          <span className="sop-badge sop-badge-ok font-mono">EPSG:4326</span>
          <span className="sop-badge sop-sh-an font-mono">150 DPI JPG</span>
          <span className="sop-badge sop-badge-muted font-mono">8-Bit DEFLATE TIF</span>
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
            <div className="gis-pill-sub">{prod.sub}</div>
          </button>
        ))}
      </div>

      {/* Contextual Controls Bar */}
      <div className="gis-controls-card">
        <div className="sop-control-row">
          {/* Date Controls */}
          {mapFamily === 'HARIAN_BINTAN' && (
            <>
              <label className="sop-inline-label">
                <span>Tanggal Hujan:</span>
                <input
                  type="date"
                  className="sop-input"
                  value={dateStr}
                  onChange={(e) => setDateStr(e.target.value)}
                />
              </label>
              <label className="gis-checkbox-label">
                <input
                  type="checkbox"
                  checked={forceExtreme}
                  onChange={(e) => setForceExtreme(e.target.checked)}
                />
                <span>Mode Ekstrem (Suffix _EKSTREM)</span>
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
                <span>Mode Ekstrem (_EKSTREM)</span>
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

          {/* Layer Selector for Dasarian & Bulanan */}
          {mapFamily === 'DASARIAN_CH_SH' && (
            <div className="sop-seg-group">
              <button
                type="button"
                className={`sop-seg-btn ${layer === 'CH' ? 'active' : ''}`}
                onClick={() => setLayer('CH')}
              >
                Curah Hujan (CH)
              </button>
              <button
                type="button"
                className={`sop-seg-btn ${layer === 'SH' ? 'active' : ''}`}
                onClick={() => setLayer('SH')}
              >
                Sifat Hujan (SH)
              </button>
            </div>
          )}

          {mapFamily === 'BULANAN' && (
            <div className="sop-seg-group">
              {[
                { id: 'CH', label: 'CH' },
                { id: 'SH', label: 'SH' },
                { id: 'HH', label: 'Hari Hujan' },
                { id: 'SPI', label: 'SPI' },
              ].map((item) => (
                <button
                  key={item.id}
                  type="button"
                  className={`sop-seg-btn ${layer === item.id ? 'active' : ''}`}
                  onClick={() => {
                    setLayer(item.id);
                    if (item.id === 'HH') setMode('ANALISIS');
                  }}
                >
                  {item.label}
                </button>
              ))}
            </div>
          )}

          {mapFamily === 'BULANAN' && layer === 'SPI' && (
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
                onClick={() => setMode('ANALISIS')}
              >
                Analisis (Obs)
              </button>
              <button
                type="button"
                className={`sop-seg-btn ${mode === 'PREDIKSI' ? 'active' : ''}`}
                onClick={() => setMode('PREDIKSI')}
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

        {/* Layout Selector + 1-Click Actions */}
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
              <span>{previewLoading ? 'Merender 150 DPI...' : 'Pratinjau Peta'}</span>
            </button>

            <button
              type="button"
              className="sop-btn-secondary"
              disabled={Boolean(downloadingFmt)}
              onClick={() => runDownload('JPG')}
            >
              <ImageIcon size={14} />
              <span>{downloadingFmt === 'JPG' ? 'Mengunduh...' : 'Unduh JPG'}</span>
            </button>

            <button
              type="button"
              className="sop-btn-secondary"
              disabled={Boolean(downloadingFmt)}
              onClick={() => runDownload('TIF')}
            >
              <Download size={14} />
              <span>{downloadingFmt === 'TIF' ? 'Mengunduh...' : 'Unduh GeoTIFF (8-Bit)'}</span>
            </button>

            <button
              type="button"
              className="sop-btn-primary"
              disabled={Boolean(downloadingFmt)}
              onClick={() => runDownload('ZIP')}
              title="Bundel seluruh layout JPG (150 DPI) + GeoTIFF 8-bit dalam 1 arsip ZIP"
            >
              <Archive size={14} />
              <span>{downloadingFmt === 'ZIP' ? 'Membungkus ZIP...' : 'Unduh Paket Lengkap (.ZIP)'}</span>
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

      {/* Live 150 DPI Map Preview Area */}
      <div className="gis-preview-box">
        <div className="gis-preview-head">
          <div className="gis-preview-title">
            <MapIcon size={15} />
            <span>Pratinjau Peta Resmi (150 DPI)</span>
            {previewFilename && <span className="gis-preview-fname font-mono">{previewFilename}</span>}
          </div>
          {previewMeta && (
            <div className="gis-preview-meta font-mono">
              <span>Layout: {previewMeta.layout}</span>
              {previewMeta.stationsUsed && <span>• {previewMeta.stationsUsed} Pos</span>}
              <span>• {previewMeta.sizeKb} KB</span>
              {previewMeta.isExtreme && (
                <span className="sop-badge sop-badge-danger">EKSTREM &gt;150 mm</span>
              )}
            </div>
          )}
        </div>

        <div className="gis-preview-canvas">
          {previewLoading && (
            <div className="gis-preview-placeholder">
              <Loader2 size={26} className="gis-spin" />
              <div>Menjalankan interpolasi IDW land-mask &amp; merender peta 150 DPI...</div>
            </div>
          )}

          {!previewLoading && !previewUrl && (
            <div className="gis-preview-placeholder">
              <MapIcon size={28} />
              <div>
                Pilih produk peta, periode, dan tata letak di atas lalu klik <strong>Pratinjau Peta</strong>.
              </div>
              <div className="gis-preview-hint">
                Paket ZIP Dasarian CH &amp; SH menghasilkan otomatis <strong>6 JPG (Kepri, Per Pulau, Bintan) + 2 GeoTIFF 8-Bit</strong>.
              </div>
            </div>
          )}

          {!previewLoading && previewUrl && (
            <img
              src={previewUrl}
              alt={previewFilename || 'Pratinjau Peta GIS BMKG Kepri'}
              className="gis-preview-img"
            />
          )}
        </div>
      </div>
    </section>
  );
}
