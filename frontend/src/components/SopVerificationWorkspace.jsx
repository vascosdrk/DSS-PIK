import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  AlertTriangle,
  BarChart3,
  Calendar,
  CheckCircle2,
  ClipboardCheck,
  CloudRain,
  Copy,
  Download,
  FileSpreadsheet,
  Mail,
  Map as MapIcon,
  MessageSquare,
  RefreshCw,
} from 'lucide-react';
import { API_ENDPOINTS, authFetch } from '../config';
import GisMapGeneratorPanel from './GisMapGeneratorPanel';
import KartuHujanForm from './KartuHujanForm';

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

function parsePeriodDefaults(periodId) {
  const m = String(periodId || '').match(/^(\d{4})-(\d{2})-das([123])$/i);
  if (m) {
    return { year: Number(m[1]), month: Number(m[2]), dasarian: Number(m[3]) };
  }
  const now = new Date();
  const day = now.getDate();
  return {
    year: now.getFullYear(),
    month: now.getMonth() + 1,
    dasarian: day <= 10 ? 1 : day <= 20 ? 2 : 3,
  };
}

function defaultIsoDate() {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, '0');
  const d = String(now.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

function fmtNum(val, digits = 2) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return '-';
  return Number(val).toFixed(digits);
}

export default function SopVerificationWorkspace({ activePeriodId }) {
  const initial = useMemo(() => parsePeriodDefaults(activePeriodId), [activePeriodId]);

  // Sub-tab: 'operasional' | 'sifat-hujan' | 'verifikasi' | 'pemetaan'
  const [subTab, setSubTab] = useState('operasional');
  const [gisPreset, setGisPreset] = useState(null);

  // Shared period controls
  const [year, setYear] = useState(initial.year);
  const [month, setMonth] = useState(initial.month);
  const [dasarian, setDasarian] = useState(initial.dasarian);

  // Copy toast feedback
  const [copyFeedback, setCopyFeedback] = useState('');
  const [downloadingKey, setDownloadingKey] = useState('');
  const [exportError, setExportError] = useState('');

  // --- Sub-view 1: Operasional Harian & Dasarian ---
  const [dailyDate, setDailyDate] = useState(defaultIsoDate);
  const [dailyData, setDailyData] = useState(null);
  const [dailyLoading, setDailyLoading] = useState(false);
  const [dailyError, setDailyError] = useState('');

  const [compData, setCompData] = useState(null);
  const [compLoading, setCompLoading] = useState(false);
  const [compError, setCompError] = useState('');
  const [expandedRegion, setExpandedRegion] = useState(null);

  // --- Sub-view 2: Analisis & Prakiraan Sifat Hujan (ASH/PSH) ---
  const [shResolution, setShResolution] = useState('DASARIAN');
  const [shSource, setShSource] = useState('ANALYSIS'); // 'ANALYSIS' | 'FORECAST'
  const [shVintage, setShVintage] = useState('');
  const [shData, setShData] = useState(null);
  const [shLoading, setShLoading] = useState(false);
  const [shError, setShError] = useState('');

  // --- Sub-view 3: Verifikasi Prakiraan (CH & SH) ---
  const [verResolution, setVerResolution] = useState('DASARIAN');
  const [verVintage, setVerVintage] = useState('');
  const [verData, setVerData] = useState(null);
  const [verAnnual, setVerAnnual] = useState(null);
  const [verLoading, setVerLoading] = useState(false);
  const [verError, setVerError] = useState('');
  const [matrixDisplay, setMatrixDisplay] = useState('freq'); // 'freq' | 'pct'
  const [verDetailTab, setVerDetailTab] = useState('ch'); // 'ch' | 'sh' | 'annual'

  const showCopyToast = useCallback((label) => {
    setCopyFeedback(label);
    setTimeout(() => setCopyFeedback(''), 2500);
  }, []);

  const copyText = useCallback(
    async (text, label) => {
      if (!text) return;
      try {
        if (navigator && navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(text);
        } else {
          const ta = document.createElement('textarea');
          ta.value = text;
          document.body.appendChild(ta);
          ta.select();
          document.execCommand('copy');
          document.body.removeChild(ta);
        }
        showCopyToast(label);
      } catch (err) {
        setExportError(`Gagal menyalin ke clipboard: ${err.message}`);
      }
    },
    [showCopyToast]
  );

  const triggerDownload = useCallback(async (url, fallbackFilename, key) => {
    setDownloadingKey(key);
    setExportError('');
    try {
      const res = await authFetch(url);
      if (!res.ok) {
        const errJson = await res.json().catch(() => ({}));
        throw new Error(errJson.detail || `Gagal mengunduh file (HTTP ${res.status})`);
      }
      const disp = res.headers.get('Content-Disposition') || '';
      const fnMatch = disp.match(/filename="?([^"]+)"?/i);
      const filename = fnMatch ? fnMatch[1] : fallbackFilename;
      const blob = await res.blob();
      const objUrl = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = objUrl;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(objUrl);
    } catch (err) {
      setExportError(err.message || 'Gagal mengunduh file Excel');
    } finally {
      setDownloadingKey('');
    }
  }, []);

  // Fetch Daily Summary (SOP H2 & H3)
  const fetchDailySummary = useCallback(async (targetDate) => {
    setDailyLoading(true);
    setDailyError('');
    try {
      const res = await authFetch(API_ENDPOINTS.SOP_DAILY_SUMMARY(targetDate));
      if (!res.ok) {
        const errJ = await res.json().catch(() => ({}));
        throw new Error(errJ.detail || `HTTP ${res.status}`);
      }
      const data = await res.json();
      setDailyData(data);
    } catch (err) {
      setDailyError(err.message || 'Gagal memuat ringkasan hujan harian');
    } finally {
      setDailyLoading(false);
    }
  }, []);

  // Fetch Dasarian Completeness (SOP D1 & D2)
  const fetchCompleteness = useCallback(async (y, m, d) => {
    setCompLoading(true);
    setCompError('');
    try {
      const res = await authFetch(API_ENDPOINTS.SOP_DASARIAN_COMPLETENESS(y, m, d));
      if (!res.ok) {
        const errJ = await res.json().catch(() => ({}));
        throw new Error(errJ.detail || `HTTP ${res.status}`);
      }
      const data = await res.json();
      setCompData(data);
    } catch (err) {
      setCompError(err.message || 'Gagal memuat kelengkapan dasarian');
    } finally {
      setCompLoading(false);
    }
  }, []);

  // Fetch Sifat Hujan (ASH/PSH)
  const fetchSifatHujan = useCallback(async () => {
    setShLoading(true);
    setShError('');
    try {
      const params = {
        year,
        month,
        resolution: shResolution,
        source: shSource,
      };
      if (shResolution === 'DASARIAN') params.dasarian = dasarian;
      if (shSource === 'FORECAST' && shVintage) params.vintage_date = shVintage;
      const res = await authFetch(API_ENDPOINTS.SOP_SIFAT_HUJAN(params));
      if (!res.ok) {
        const errJ = await res.json().catch(() => ({}));
        throw new Error(errJ.detail || `HTTP ${res.status}`);
      }
      const data = await res.json();
      setShData(data);
    } catch (err) {
      setShError(err.message || 'Gagal memuat data Sifat Hujan');
    } finally {
      setShLoading(false);
    }
  }, [year, month, dasarian, shResolution, shSource, shVintage]);

  // Fetch Verification (CH 9x9, SH 3x3, Annual)
  const fetchVerification = useCallback(async () => {
    setVerLoading(true);
    setVerError('');
    try {
      const sumParams = { year, month, resolution: verResolution };
      if (verResolution === 'DASARIAN') sumParams.dasarian = dasarian;
      if (verVintage) sumParams.vintage_date = verVintage;

      const [resSum, resAnn] = await Promise.all([
        authFetch(API_ENDPOINTS.VERIFICATION_SUMMARY(sumParams)),
        authFetch(API_ENDPOINTS.VERIFICATION_ANNUAL({ year, resolution: verResolution })),
      ]);
      if (!resSum.ok) {
        const errJ = await resSum.json().catch(() => ({}));
        throw new Error(errJ.detail || `HTTP ${resSum.status}`);
      }
      const sumJson = await resSum.json();
      setVerData(sumJson);
      if (resAnn.ok) {
        const annJson = await resAnn.json();
        setVerAnnual(annJson);
      }
    } catch (err) {
      setVerError(err.message || 'Gagal memuat hasil verifikasi prakiraan');
    } finally {
      setVerLoading(false);
    }
  }, [year, month, dasarian, verResolution, verVintage]);

  useEffect(() => {
    if (subTab === 'operasional') {
      fetchDailySummary(dailyDate);
      fetchCompleteness(year, month, dasarian);
    }
  }, [subTab, dailyDate, year, month, dasarian, fetchDailySummary, fetchCompleteness]);

  useEffect(() => {
    if (subTab === 'sifat-hujan') {
      fetchSifatHujan();
    }
  }, [subTab, fetchSifatHujan]);

  useEffect(() => {
    if (subTab === 'verifikasi') {
      fetchVerification();
    }
  }, [subTab, fetchVerification]);

  const yearOptions = useMemo(() => {
    const out = [];
    for (let y = 2024; y <= 2028; y += 1) out.push(y);
    return out;
  }, []);

  const hthEmail = compData?.hth_email_meta;

  return (
    <div className="sop-workspace">
      {/* Workspace Header & Sub-Navigation */}
      <div className="sop-header-bar">
        <div className="sop-header-title">
          <div className="sop-eyebrow">TUGAS RUTIN HARIAN &amp; DASARIAN BMKG KEPRI</div>
          <h2>Operasional</h2>
          <p>
            Rekapitulasi Harian &amp; Dasarian 57 Pos Kanonis (52 Manual + 5 ARG), Sifat Hujan (ASH/PSH),
            Verifikasi CH 9&times;9 &amp; SH 3&times;3, Ekspor Excel 1-Klik, dan Pemetaan Otomatis GIS.
          </p>
        </div>

        <div className="sop-subtabs" role="tablist" aria-label="Sub-menu Operasional SOP">
          <button
            type="button"
            role="tab"
            aria-selected={subTab === 'operasional'}
            className={`sop-subtab-btn ${subTab === 'operasional' ? 'active' : ''}`}
            onClick={() => setSubTab('operasional')}
          >
            <ClipboardCheck size={15} />
            <span>Operasional Harian &amp; Dasarian</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={subTab === 'sifat-hujan'}
            className={`sop-subtab-btn ${subTab === 'sifat-hujan' ? 'active' : ''}`}
            onClick={() => setSubTab('sifat-hujan')}
          >
            <CloudRain size={15} />
            <span>Sifat Hujan (ASH / PSH)</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={subTab === 'verifikasi'}
            className={`sop-subtab-btn ${subTab === 'verifikasi' ? 'active' : ''}`}
            onClick={() => setSubTab('verifikasi')}
          >
            <BarChart3 size={15} />
            <span>Verifikasi Prakiraan (CH &amp; SH)</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={subTab === 'pemetaan'}
            className={`sop-subtab-btn ${subTab === 'pemetaan' ? 'active' : ''}`}
            onClick={() => setSubTab('pemetaan')}
          >
            <MapIcon size={15} />
            <span>Pemetaan Otomatis (GIS)</span>
          </button>
        </div>
      </div>

      {copyFeedback && (
        <div className="sop-toast-banner" role="status">
          <CheckCircle2 size={15} />
          <span>{copyFeedback}</span>
        </div>
      )}

      {exportError && (
        <div className="sop-error-banner" role="alert">
          <AlertTriangle size={15} />
          <span>{exportError}</span>
        </div>
      )}

      {/* ===================================================================== */}
      {/* SUB-VIEW 1: OPERASIONAL HARIAN & DASARIAN (SOP H2, H3, D1, D2, D4)     */}
      {/* ===================================================================== */}
      {subTab === 'operasional' && (
        <div className="sop-section-stack">
          {/* 0. Multi-Region "Kartu Hujan" Manual Daily Input Form */}
          <KartuHujanForm
            selectedDate={dailyDate}
            onDateChange={(nextDate) => setDailyDate(nextDate)}
            onSaved={(savedDate) => {
              fetchDailySummary(savedDate);
              fetchCompleteness(year, month, dasarian);
            }}
            onOpenExtremeMap={(targetDate) => {
              setGisPreset({
                mapFamily: 'HARIAN_BINTAN',
                date: targetDate,
                forceExtreme: true,
                nonce: Date.now(),
              });
              setSubTab('pemetaan');
            }}
          />

          {/* A. Daily Extreme Alert & 18-Station Bintan Recap (SOP H2 & H3) */}
          <section className="sop-panel">
            <div className="sop-panel-head">
              <div>
                <h3>Pemantauan Harian Pulau Bintan &amp; Peringatan Hujan Ekstrem (SOP H2 &amp; H3)</h3>
                <p className="sop-panel-sub">
                  Deteksi otomatis hujan harian ekstrem (&gt; 150 mm) seluruh 57 pos Kepri sebagai pemicu Peta Hujan Harian Ekstrem.
                </p>
              </div>
              <div className="sop-control-row">
                <label className="sop-inline-label">
                  <Calendar size={14} />
                  <span>Tanggal:</span>
                  <input
                    type="date"
                    className="sop-input"
                    value={dailyDate}
                    onChange={(e) => setDailyDate(e.target.value)}
                  />
                </label>
                <button
                  type="button"
                  className="sop-btn-secondary"
                  onClick={() => fetchDailySummary(dailyDate)}
                  disabled={dailyLoading}
                >
                  <RefreshCw size={14} />
                  <span>Muat Ulang</span>
                </button>
              </div>
            </div>

            {dailyError && <div className="sop-error-banner">{dailyError}</div>}

            {dailyData && (
              <>
                <div
                  className={`sop-alert-banner ${
                    dailyData.extreme_alert ? 'sop-alert-danger' : 'sop-alert-ok'
                  }`}
                >
                  {dailyData.extreme_alert ? <AlertTriangle size={18} /> : <CheckCircle2 size={18} />}
                  <div style={{ flex: 1 }}>
                    <strong>
                      {dailyData.extreme_alert
                        ? 'PERINGATAN HUJAN EKSTREM HARIAN (> 150 mm) — SOP H3 AKTIF'
                        : 'Status Harian Normal — Tidak Ada Hujan Ekstrem (> 150 mm)'}
                    </strong>
                    <div className="sop-alert-detail">
                      {dailyData.extreme_message} | Pelaporan Tanggal {dailyData.date}:{' '}
                      <span className="font-mono">
                        Bintan {dailyData.bintan_reported}/{dailyData.bintan_total} pos
                      </span>
                      ,{' '}
                      <span className="font-mono">
                        Provinsi {dailyData.province_reported}/{dailyData.province_total} pos
                      </span>
                    </div>
                  </div>
                  {dailyData.extreme_alert && (
                    <button
                      type="button"
                      className="sop-btn-danger"
                      onClick={() => {
                        setGisPreset({
                          mapFamily: 'HARIAN_BINTAN',
                          date: dailyDate,
                          forceExtreme: true,
                          nonce: Date.now(),
                        });
                        setSubTab('pemetaan');
                      }}
                    >
                      <MapIcon size={14} />
                      <span>Buat Peta Ekstrem Sekarang</span>
                    </button>
                  )}
                </div>

                {dailyData.extreme_alert && dailyData.extreme_stations?.length > 0 && (
                  <div className="sop-extreme-chips">
                    {dailyData.extreme_stations.map((st) => (
                      <span key={st.station_id} className="sop-extreme-chip font-mono">
                        {st.station_name} ({st.kabupaten}): {fmtNum(st.rainfall_mm, 1)} mm
                      </span>
                    ))}
                  </div>
                )}

                <div className="sop-table-wrap">
                  <table className="sop-table">
                    <thead>
                      <tr>
                        <th>No</th>
                        <th>ID Pos</th>
                        <th>Nama Pos (18 Pos Pulau Bintan &amp; Tanjungpinang)</th>
                        <th>Kabupaten/Kota</th>
                        <th className="num">Curah Hujan (mm)</th>
                        <th className="center">Status</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(dailyData.bintan_stations || []).map((st, idx) => (
                        <tr
                          key={st.station_id}
                          className={
                            st.rainfall_mm != null && st.rainfall_mm > 150 ? 'sop-row-extreme' : ''
                          }
                        >
                          <td className="center font-mono">{idx + 1}</td>
                          <td className="font-mono">{st.station_id}</td>
                          <td>{st.station_name}</td>
                          <td>{st.kabupaten}</td>
                          <td className="num font-mono">
                            {st.display_value !== '' ? st.display_value : '-'}
                          </td>
                          <td className="center">
                            {st.reported ? (
                              <span className="sop-badge sop-badge-ok">Terlapor</span>
                            ) : (
                              <span className="sop-badge sop-badge-muted">Belum Lapor</span>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </section>

          {/* B. Dasarian Completeness, WA Reminder & 1-Click SOP D1 / D4 Exports */}
          <section className="sop-panel">
            <div className="sop-panel-head">
              <div>
                <h3>Kelengkapan Data Dasarian (6 Wilayah / 57 Pos) &amp; Ekspor SOP D1 / D4</h3>
                <p className="sop-panel-sub">
                  Pantau kelengkapan laporan harian per wilayah, salin pengingat WA Grup, dan unduh file Excel resmi 1-klik.
                </p>
              </div>
              <div className="sop-control-row">
                <select
                  className="sop-select"
                  value={year}
                  onChange={(e) => setYear(Number(e.target.value))}
                  aria-label="Tahun Dasarian"
                >
                  {yearOptions.map((y) => (
                    <option key={y} value={y}>{y}</option>
                  ))}
                </select>
                <select
                  className="sop-select"
                  value={month}
                  onChange={(e) => setMonth(Number(e.target.value))}
                  aria-label="Bulan Dasarian"
                >
                  {MONTHS_ID.map((m) => (
                    <option key={m.value} value={m.value}>{m.label}</option>
                  ))}
                </select>
                <select
                  className="sop-select"
                  value={dasarian}
                  onChange={(e) => setDasarian(Number(e.target.value))}
                  aria-label="Dasarian"
                >
                  {DASARIANS.map((d) => (
                    <option key={d.value} value={d.value}>{d.label}</option>
                  ))}
                </select>
              </div>
            </div>

            {/* 1-Click Action Bar */}
            <div className="sop-export-bar">
              <button
                type="button"
                className="sop-btn-primary"
                disabled={downloadingKey === 'bintan'}
                onClick={() =>
                  triggerDownload(
                    API_ENDPOINTS.SOP_EXPORT_POS_HUJAN_BINTAN(year, month, dasarian),
                    `Pos_Hujan_Tanjungpinang_${year}_${month}_D${dasarian}.xlsx`,
                    'bintan'
                  )
                }
              >
                <FileSpreadsheet size={15} />
                <span>
                  {downloadingKey === 'bintan'
                    ? 'Menyiapkan Excel Bintan...'
                    : 'Unduh Excel Pos Hujan Bintan (SOP D1)'}
                </span>
              </button>

              <button
                type="button"
                className="sop-btn-primary sop-btn-teal"
                disabled={downloadingKey === 'hth'}
                onClick={() =>
                  triggerDownload(
                    API_ENDPOINTS.SOP_EXPORT_HTH_PUSAT(year, month, dasarian),
                    '00. Kepulauan Riau HTH KEPRI.xlsx',
                    'hth'
                  )
                }
              >
                <Download size={15} />
                <span>
                  {downloadingKey === 'hth'
                    ? 'Menyiapkan HTH Pusat...'
                    : 'Unduh Excel HTH Pusat 57 Pos (SOP D4)'}
                </span>
              </button>

              {hthEmail && (
                <button
                  type="button"
                  className="sop-btn-secondary"
                  onClick={() =>
                    copyText(
                      `Kepada: ${hthEmail.to}\nSubjek: ${hthEmail.subject}`,
                      'Tujuan & Subjek Email HTH Pusat disalin!'
                    )
                  }
                >
                  <Mail size={14} />
                  <span>Salin Subjek Email ({hthEmail.to})</span>
                </button>
              )}
            </div>

            {hthEmail && (
              <div className="sop-email-hint font-mono">
                SOP D4 Email: <strong>{hthEmail.to}</strong> | Subjek:{' '}
                <strong>{hthEmail.subject}</strong> | File: <strong>{hthEmail.filename}</strong> ({hthEmail.deadline_note})
              </div>
            )}

            {compError && <div className="sop-error-banner">{compError}</div>}

            {compData && (
              <>
                {/* 6-Region Completeness Grid */}
                <div className="sop-region-grid">
                  {(compData.regions || []).map((reg) => {
                    const isOpen = expandedRegion === reg.region_code;
                    return (
                      <div
                        key={reg.region_code}
                        className={`sop-region-card ${reg.is_complete ? 'complete' : 'incomplete'}`}
                      >
                        <div className="sop-region-head">
                          <strong>{reg.region_label}</strong>
                          <span className={`sop-badge ${reg.is_complete ? 'sop-badge-ok' : 'sop-badge-warn'}`}>
                            {fmtNum(reg.completeness_pct, 1)}%
                          </span>
                        </div>
                        <div className="sop-region-meta font-mono">
                          <span>
                            Lengkap: <strong>{reg.complete_stations}/{reg.total_stations}</strong> pos
                          </span>
                          <span>
                            Hari: {reg.reported_days}/{reg.expected_days}
                          </span>
                        </div>
                        <div className="sop-region-sub">
                          Manual: {reg.manual_stations} | ARG: {reg.arg_stations}
                        </div>
                        {reg.incomplete_stations > 0 && (
                          <button
                            type="button"
                            className="sop-link-btn"
                            onClick={() => setExpandedRegion(isOpen ? null : reg.region_code)}
                          >
                            {isOpen
                              ? 'Sembunyikan pos belum lengkap'
                              : `Lihat ${reg.incomplete_stations} pos belum lengkap`}
                          </button>
                        )}
                        {isOpen && reg.missing_stations?.length > 0 && (
                          <ul className="sop-missing-list">
                            {reg.missing_stations.map((ms) => (
                              <li key={ms.station_id}>
                                <span className="font-mono">{ms.station_name}</span>{' '}
                                ({ms.reported_days}/{ms.expected_days} hr
                                {ms.is_arg ? ', ARG' : ''})
                              </li>
                            ))}
                          </ul>
                        )}
                      </div>
                    );
                  })}
                </div>

                {/* ARG Summary Strip */}
                {compData.arg_breakdown && (
                  <div className="sop-arg-strip">
                    <strong>Status 5 Pos ARG (Hanya CH &amp; HTH, dikecualikan dari SH/Verifikasi):</strong>
                    <div className="sop-arg-pills">
                      {compData.arg_breakdown.stations.map((a) => (
                        <span
                          key={a.station_id}
                          className={`sop-badge font-mono ${a.is_complete ? 'sop-badge-ok' : 'sop-badge-muted'}`}
                        >
                          {a.station_name} ({a.kabupaten}): {a.reported_days}/{a.expected_days} hr
                        </span>
                      ))}
                    </div>
                  </div>
                )}

                {/* WA Grup Reminder Copy Box */}
                <div className="sop-wa-box">
                  <div className="sop-wa-head">
                    <div className="sop-wa-title">
                      <MessageSquare size={15} />
                      <strong>Teks Pengingat WA Grup Data Pos Hujan Kepri (SOP D1 &amp; D2)</strong>
                    </div>
                    <button
                      type="button"
                      className="sop-btn-secondary"
                      onClick={() =>
                        copyText(compData.wa_reminder_text, 'Teks Reminder WA Grup berhasil disalin!')
                      }
                    >
                      <Copy size={14} />
                      <span>Salin Teks WA Grup</span>
                    </button>
                  </div>
                  <pre className="sop-wa-preview">{compData.wa_reminder_text}</pre>
                </div>
              </>
            )}

            {compLoading && !compData && (
              <div className="sop-loading">Memuat kelengkapan data 57 pos...</div>
            )}
          </section>
        </div>
      )}

      {/* ===================================================================== */}
      {/* SUB-VIEW 2: ANALISIS & PRAKIRAAN SIFAT HUJAN (ASH / PSH — 52 MANUAL)  */}
      {/* ===================================================================== */}
      {subTab === 'sifat-hujan' && (
        <section className="sop-panel">
          <div className="sop-panel-head">
            <div>
              <h3>Analisis &amp; Prakiraan Sifat Hujan (ASH / PSH — 52 Pos Manual)</h3>
              <p className="sop-panel-sub">
                Perbandingan curah hujan terhadap normal klimatologi BMKG Kepri (BN &lt; 85%, N 85–115%, AN &gt; 115%). 5 Pos ARG dikecualikan.
              </p>
            </div>
            <div className="sop-control-row">
              <div className="sop-seg-group">
                <button
                  type="button"
                  className={`sop-seg-btn ${shResolution === 'DASARIAN' ? 'active' : ''}`}
                  onClick={() => { setShResolution('DASARIAN'); setShVintage(''); }}
                >
                  Dasarian
                </button>
                <button
                  type="button"
                  className={`sop-seg-btn ${shResolution === 'BULANAN' ? 'active' : ''}`}
                  onClick={() => { setShResolution('BULANAN'); setShVintage(''); }}
                >
                  Bulanan
                </button>
              </div>
              <div className="sop-seg-group">
                <button
                  type="button"
                  className={`sop-seg-btn ${shSource === 'ANALYSIS' ? 'active' : ''}`}
                  onClick={() => { setShSource('ANALYSIS'); setShVintage(''); }}
                >
                  Analisis Obs (ASH)
                </button>
                <button
                  type="button"
                  className={`sop-seg-btn ${shSource === 'FORECAST' ? 'active' : ''}`}
                  onClick={() => { setShSource('FORECAST'); setShVintage(''); }}
                >
                  Prakiraan ECMWF (PSH)
                </button>
              </div>
              <select className="sop-select" value={year} onChange={(e) => setYear(Number(e.target.value))}>
                {yearOptions.map((y) => (
                  <option key={y} value={y}>{y}</option>
                ))}
              </select>
              <select className="sop-select" value={month} onChange={(e) => setMonth(Number(e.target.value))}>
                {MONTHS_ID.map((m) => (
                  <option key={m.value} value={m.value}>{m.label}</option>
                ))}
              </select>
              {shResolution === 'DASARIAN' && (
                <select className="sop-select" value={dasarian} onChange={(e) => setDasarian(Number(e.target.value))}>
                  {DASARIANS.map((d) => (
                    <option key={d.value} value={d.value}>{d.label}</option>
                  ))}
                </select>
              )}
              {shSource === 'FORECAST' && shData?.available_vintages?.length > 0 && (
                <select
                  className="sop-select"
                  value={shVintage || shData.selected_vintage || ''}
                  onChange={(e) => setShVintage(e.target.value)}
                >
                  {shData.available_vintages.map((v) => (
                    <option key={v} value={v}>Vintage {v}</option>
                  ))}
                </select>
              )}
              <button
                type="button"
                className="sop-btn-primary"
                disabled={downloadingKey === 'sh'}
                onClick={() =>
                  triggerDownload(
                    API_ENDPOINTS.SOP_EXPORT_SIFAT_HUJAN({
                      year,
                      month,
                      dasarian: shResolution === 'DASARIAN' ? dasarian : undefined,
                      resolution: shResolution,
                      source: shSource,
                      vintage_date: shSource === 'FORECAST' ? shVintage || undefined : undefined,
                    }),
                    `${shSource === 'FORECAST' ? 'PSH' : 'ASH'}_Kepri_${year}_${month}.xlsx`,
                    'sh'
                  )
                }
              >
                <Download size={14} />
                <span>Unduh Excel</span>
              </button>
            </div>
          </div>

          {shError && <div className="sop-error-banner">{shError}</div>}
          {shLoading && <div className="sop-loading">Menghitung Sifat Hujan 52 pos manual...</div>}

          {shData && !shLoading && (
            <>
              <div className="sop-kpi-strip">
                <div className="sop-kpi-card">
                  <span>Bawah Normal (BN)</span>
                  <strong className="font-mono sop-txt-bn">{shData.summary?.BN ?? 0} pos</strong>
                </div>
                <div className="sop-kpi-card">
                  <span>Normal (N)</span>
                  <strong className="font-mono sop-txt-n">{shData.summary?.N ?? 0} pos</strong>
                </div>
                <div className="sop-kpi-card">
                  <span>Atas Normal (AN)</span>
                  <strong className="font-mono sop-txt-an">{shData.summary?.AN ?? 0} pos</strong>
                </div>
                <div className="sop-kpi-card">
                  <span>Normal 0 / Tanpa Data</span>
                  <strong className="font-mono">
                    {(shData.summary?.NORMAL_ZERO ?? 0) + (shData.summary?.NO_DATA ?? 0)} pos
                  </strong>
                </div>
                <div className="sop-kpi-card">
                  <span>Periode Aktif</span>
                  <strong>{shData.period_label}</strong>
                </div>
              </div>

              <div className="sop-table-wrap">
                <table className="sop-table">
                  <thead>
                    <tr>
                      <th>Kode</th>
                      <th>ID Stasiun</th>
                      <th>Nama Pos</th>
                      <th>Kabupaten/Kota</th>
                      <th className="num">CH (mm)</th>
                      <th className="num">Normal (mm)</th>
                      <th className="num">% Normal</th>
                      <th className="center">Sifat Hujan</th>
                      <th className="center">Kelas GIS</th>
                      <th>Catatan / Hari</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(shData.items || []).map((item) => (
                      <tr key={item.station_id}>
                        <td className="font-mono">{item.excel_code || '-'}</td>
                        <td className="font-mono">{item.station_id}</td>
                        <td>{item.station_name}</td>
                        <td>{item.kabupaten}</td>
                        <td className="num font-mono">{fmtNum(item.ch_mm, 1)}</td>
                        <td className="num font-mono">{fmtNum(item.normal_mm, 1)}</td>
                        <td className="num font-mono">
                          {item.sh_pct != null ? `${fmtNum(item.sh_pct, 1)}%` : '-'}
                        </td>
                        <td className="center">
                          {item.sh_category ? (
                            <span className={`sop-badge sop-sh-${item.sh_category.toLowerCase()}`}>
                              {item.sh_category}
                            </span>
                          ) : (
                            <span className="sop-badge sop-badge-muted">{item.sh_note}</span>
                          )}
                        </td>
                        <td className="center font-mono">{item.sh_class_7 ?? '-'}</td>
                        <td className="font-mono">
                          {item.is_arg
                            ? '—'
                            : shSource === 'FORECAST'
                            ? item.forecast_adjustment || '-'
                            : `${item.reported_days}/${item.expected_days} hr`}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </section>
      )}

      {/* ===================================================================== */}
      {/* SUB-VIEW 3: VERIFIKASI PRAKIRAAN CH (9x9) & SH (3x3) + ANNUAL TREND   */}
      {/* ===================================================================== */}
      {subTab === 'verifikasi' && (
        <section className="sop-panel">
          <div className="sop-panel-head">
            <div>
              <h3>Verifikasi Prakiraan Curah Hujan (9&times;9) &amp; Sifat Hujan (3&times;3)</h3>
              <p className="sop-panel-sub">
                Evaluasi otomatis akurasi ECMWF ENSMEAN vs Observasi pada 52 pos manual dengan batas kelas presisi &amp; ekspor SKP.
              </p>
            </div>
            <div className="sop-control-row">
              <div className="sop-seg-group">
                <button
                  type="button"
                  className={`sop-seg-btn ${verResolution === 'DASARIAN' ? 'active' : ''}`}
                  onClick={() => { setVerResolution('DASARIAN'); setVerVintage(''); }}
                >
                  Dasarian
                </button>
                <button
                  type="button"
                  className={`sop-seg-btn ${verResolution === 'BULANAN' ? 'active' : ''}`}
                  onClick={() => { setVerResolution('BULANAN'); setVerVintage(''); }}
                >
                  Bulanan
                </button>
              </div>
              <select className="sop-select" value={year} onChange={(e) => setYear(Number(e.target.value))}>
                {yearOptions.map((y) => (
                  <option key={y} value={y}>{y}</option>
                ))}
              </select>
              <select className="sop-select" value={month} onChange={(e) => setMonth(Number(e.target.value))}>
                {MONTHS_ID.map((m) => (
                  <option key={m.value} value={m.value}>{m.label}</option>
                ))}
              </select>
              {verResolution === 'DASARIAN' && (
                <select className="sop-select" value={dasarian} onChange={(e) => setDasarian(Number(e.target.value))}>
                  {DASARIANS.map((d) => (
                    <option key={d.value} value={d.value}>{d.label}</option>
                  ))}
                </select>
              )}
              {verData?.available_vintages?.length > 0 && (
                <select
                  className="sop-select"
                  value={verVintage || verData.selected_vintage || ''}
                  onChange={(e) => setVerVintage(e.target.value)}
                >
                  {verData.available_vintages.map((v) => (
                    <option key={v} value={v}>Vintage {v}</option>
                  ))}
                </select>
              )}
              <button
                type="button"
                className="sop-btn-primary"
                disabled={downloadingKey === 'ver'}
                onClick={() =>
                  triggerDownload(
                    API_ENDPOINTS.VERIFICATION_EXPORT({
                      year,
                      month,
                      dasarian: verResolution === 'DASARIAN' ? dasarian : undefined,
                      resolution: verResolution,
                      metric: 'BOTH',
                      vintage_date: verVintage || undefined,
                    }),
                    `Verifikasi_CH_SH_${year}_${month}.xlsx`,
                    'ver'
                  )
                }
              >
                <Download size={14} />
                <span>Unduh Excel Verifikasi</span>
              </button>
            </div>
          </div>

          {verError && <div className="sop-error-banner">{verError}</div>}
          {verLoading && <div className="sop-loading">Menjalankan verifikasi CH 9&times;9 &amp; SH 3&times;3...</div>}

          {verData && !verLoading && (
            <>
              {/* Summary KPI Strip */}
              <div className="sop-kpi-strip">
                <div className="sop-kpi-card">
                  <span>Pos Terverifikasi (CH / SH)</span>
                  <strong className="font-mono">
                    {verData.ch.summary.n_stations} / {verData.sh.summary.n_stations} pos
                  </strong>
                </div>
                <div className="sop-kpi-card">
                  <span>CH Sesuai / Toleransi &le;1 Int</span>
                  <strong className="font-mono sop-txt-n">
                    {fmtNum(verData.ch.summary.sesuai_pct, 1)}% /{' '}
                    {fmtNum(verData.ch.summary.toleransi_1_interval_pct, 1)}%
                  </strong>
                </div>
                <div className="sop-kpi-card">
                  <span>SH Sesuai Total (T32)</span>
                  <strong className="font-mono sop-txt-an">
                    {fmtNum(verData.sh.summary.sesuai_total_pct, 1)}%
                  </strong>
                </div>
                <div className="sop-kpi-card">
                  <span>SH Menyimpang (T33)</span>
                  <strong className="font-mono sop-txt-bn">
                    {fmtNum(verData.sh.summary.menyimpang_pct, 1)}%
                  </strong>
                </div>
                <div className="sop-kpi-card">
                  <span>MAE / RMSE (mm)</span>
                  <strong className="font-mono">
                    {fmtNum(verData.ch.summary.mae, 1)} / {fmtNum(verData.ch.summary.rmse, 1)}
                  </strong>
                </div>
              </div>

              {/* Detail View Switcher */}
              <div className="sop-matrix-toolbar">
                <div className="sop-seg-group">
                  <button
                    type="button"
                    className={`sop-seg-btn ${verDetailTab === 'ch' ? 'active' : ''}`}
                    onClick={() => setVerDetailTab('ch')}
                  >
                    Matriks CH (9&times;9) &amp; Per Pos
                  </button>
                  <button
                    type="button"
                    className={`sop-seg-btn ${verDetailTab === 'sh' ? 'active' : ''}`}
                    onClick={() => setVerDetailTab('sh')}
                  >
                    Matriks SH (3&times;3) &amp; Per Pos
                  </button>
                  <button
                    type="button"
                    className={`sop-seg-btn ${verDetailTab === 'annual' ? 'active' : ''}`}
                    onClick={() => setVerDetailTab('annual')}
                  >
                    Rekap Tren Tahunan {year}
                  </button>
                </div>

                {verDetailTab !== 'annual' && (
                  <div className="sop-seg-group">
                    <button
                      type="button"
                      className={`sop-seg-btn ${matrixDisplay === 'freq' ? 'active' : ''}`}
                      onClick={() => setMatrixDisplay('freq')}
                    >
                      Frekuensi (Pos)
                    </button>
                    <button
                      type="button"
                      className={`sop-seg-btn ${matrixDisplay === 'pct' ? 'active' : ''}`}
                      onClick={() => setMatrixDisplay('pct')}
                    >
                      Persentase (%)
                    </button>
                  </div>
                )}
              </div>

              {/* CH 9x9 Matrix + Per-station */}
              {verDetailTab === 'ch' && (
                <div className="sop-section-stack">
                  <div className="sop-table-wrap">
                    <table className="sop-table sop-matrix-table">
                      <thead>
                        <tr>
                          <th>Prak \ Obs</th>
                          {(verData.ch.classes || []).map((c) => (
                            <th key={c.class} className="center">
                              K{c.class}
                              <br />
                              <span className="sop-th-sub">{c.label}</span>
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {(verData.ch.classes || []).map((rCls, ri) => (
                          <tr key={rCls.class}>
                            <th className="sop-row-head">
                              K{rCls.class} ({rCls.label})
                            </th>
                            {(verData.ch.classes || []).map((cCls, ci) => {
                              const val =
                                matrixDisplay === 'pct'
                                  ? verData.ch.matrix_pct[ri][ci]
                                  : verData.ch.matrix_freq[ri][ci];
                              const dev = Math.abs(ri - ci);
                              const cellClass =
                                dev === 0
                                  ? 'mat-diag'
                                  : dev === 1
                                  ? 'mat-near'
                                  : val > 0
                                  ? 'mat-miss'
                                  : '';
                              return (
                                <td key={cCls.class} className={`center font-mono ${cellClass}`}>
                                  {matrixDisplay === 'pct' ? `${fmtNum(val, 1)}%` : val}
                                </td>
                              );
                            })}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>

                  <div className="sop-table-wrap">
                    <table className="sop-table">
                      <thead>
                        <tr>
                          <th>ID Pos</th>
                          <th>Nama Pos</th>
                          <th>Kabupaten</th>
                          <th className="num">Prakiraan (mm)</th>
                          <th className="center">Kls Prak</th>
                          <th className="num">Observasi (mm)</th>
                          <th className="center">Kls Obs</th>
                          <th className="center">Pasangan</th>
                          <th className="center">Dev</th>
                          <th className="center">Status</th>
                        </tr>
                      </thead>
                      <tbody>
                        {verData.ch.rows.length === 0 ? (
                          <tr>
                            <td colSpan={10} className="center sop-empty-cell">
                              Belum ada pasangan data prakiraan &amp; observasi lengkap untuk periode ini.
                            </td>
                          </tr>
                        ) : (
                          verData.ch.rows.map((r) => (
                            <tr key={r.station_id} className={r.is_arg ? 'sop-row-arg' : ''}>
                              <td className="font-mono">{r.station_id}</td>
                              <td>{r.station_name}</td>
                              <td>{r.kabupaten}</td>
                              <td className="num font-mono">{r.is_arg ? '—' : fmtNum(r.forecast_mm, 1)}</td>
                              <td className="center font-mono">
                                {r.forecast_class != null ? `K${r.forecast_class}` : '—'}
                              </td>
                              <td className="num font-mono">{r.is_arg ? '—' : fmtNum(r.obs_mm, 1)}</td>
                              <td className="center font-mono">
                                {r.obs_class != null ? `K${r.obs_class}` : '—'}
                              </td>
                              <td className="center font-mono">{r.pair_code || '—'}</td>
                              <td className="center font-mono">{r.dev != null ? r.dev : '—'}</td>
                              <td className="center">
                                <span
                                  className={`sop-badge ${
                                    r.is_arg
                                      ? 'sop-badge-muted'
                                      : r.dev === 0
                                      ? 'sop-badge-ok'
                                      : r.dev === 1
                                      ? 'sop-badge-warn'
                                      : 'sop-badge-danger'
                                  }`}
                                >
                                  {r.verdict}
                                </span>
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {/* SH 3x3 Matrix + Per-station */}
              {verDetailTab === 'sh' && (
                <div className="sop-section-stack">
                  <div className="sop-sh-matrix-layout">
                    <div className="sop-table-wrap">
                      <table className="sop-table sop-matrix-table">
                        <thead>
                          <tr>
                            <th>Prak SH \ Obs SH</th>
                            {verData.sh.classes.map((c) => (
                              <th key={c} className="center">{c}</th>
                            ))}
                          </tr>
                        </thead>
                        <tbody>
                          {verData.sh.classes.map((rLbl, ri) => (
                            <tr key={rLbl}>
                              <th className="sop-row-head">{rLbl}</th>
                              {verData.sh.classes.map((cLbl, ci) => {
                                const val =
                                  matrixDisplay === 'pct'
                                    ? verData.sh.matrix_pct[ri][ci]
                                    : verData.sh.matrix_freq[ri][ci];
                                const dev = Math.abs(ri - ci);
                                const cellClass =
                                  dev === 0 ? 'mat-diag' : dev === 1 ? 'mat-near' : 'mat-miss';
                                return (
                                  <td key={cLbl} className={`center font-mono ${cellClass}`}>
                                    {matrixDisplay === 'pct' ? `${fmtNum(val, 1)}%` : val}
                                  </td>
                                );
                              })}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>

                    <div className="sop-sh-summary-box">
                      <h4>Ringkasan Resmi Verifikasi SH</h4>
                      {(verData.sh.summary.group_breakdown || []).map((g) => (
                        <div key={g.label} className="sop-sh-summary-row">
                          <span>{g.label}</span>
                          <strong className="font-mono">
                            {g.count} pos ({fmtNum(g.pct, 2)}%)
                          </strong>
                        </div>
                      ))}
                      <div className="sop-sh-summary-row sop-sh-total-row">
                        <span>T32 — Sesuai Total (Sesuai + Mendekati)</span>
                        <strong className="font-mono">
                          {fmtNum(verData.sh.summary.sesuai_total_pct, 2)}%
                        </strong>
                      </div>
                      <div className="sop-sh-summary-row">
                        <span>T33 — Menyimpang (BN &amp; AN)</span>
                        <strong className="font-mono">
                          {fmtNum(verData.sh.summary.menyimpang_pct, 2)}%
                        </strong>
                      </div>
                    </div>
                  </div>

                  <div className="sop-table-wrap">
                    <table className="sop-table">
                      <thead>
                        <tr>
                          <th>ID Pos</th>
                          <th>Nama Pos</th>
                          <th className="num">Normal (mm)</th>
                          <th className="num">Prak (%)</th>
                          <th className="center">Prak SH</th>
                          <th className="num">Obs (%)</th>
                          <th className="center">Obs SH</th>
                          <th className="center">Pasangan</th>
                          <th className="center">Status</th>
                        </tr>
                      </thead>
                      <tbody>
                        {verData.sh.rows.length === 0 ? (
                          <tr>
                            <td colSpan={9} className="center sop-empty-cell">
                              Belum ada pasangan data SH valid untuk periode ini.
                            </td>
                          </tr>
                        ) : (
                          verData.sh.rows.map((r) => (
                            <tr key={r.station_id} className={r.is_arg ? 'sop-row-arg' : ''}>
                              <td className="font-mono">{r.station_id}</td>
                              <td>{r.station_name}</td>
                              <td className="num font-mono">{r.is_arg ? '—' : fmtNum(r.normal_mm, 1)}</td>
                              <td className="num font-mono">
                                {r.forecast_sh_pct != null ? `${fmtNum(r.forecast_sh_pct, 1)}%` : '—'}
                              </td>
                              <td className="center">
                                {r.forecast_sh_category ? (
                                  <span className={`sop-badge sop-sh-${r.forecast_sh_category.toLowerCase()}`}>
                                    {r.forecast_sh_category}
                                  </span>
                                ) : (
                                  <span className="font-mono">—</span>
                                )}
                              </td>
                              <td className="num font-mono">
                                {r.obs_sh_pct != null ? `${fmtNum(r.obs_sh_pct, 1)}%` : '—'}
                              </td>
                              <td className="center">
                                {r.obs_sh_category ? (
                                  <span className={`sop-badge sop-sh-${r.obs_sh_category.toLowerCase()}`}>
                                    {r.obs_sh_category}
                                  </span>
                                ) : (
                                  <span className="font-mono">—</span>
                                )}
                              </td>
                              <td className="center font-mono">{r.pair_code || '—'}</td>
                              <td className="center">
                                <span
                                  className={`sop-badge ${
                                    r.is_arg
                                      ? 'sop-badge-muted'
                                      : r.dev === 0
                                      ? 'sop-badge-ok'
                                      : r.dev === 1
                                      ? 'sop-badge-warn'
                                      : 'sop-badge-danger'
                                  }`}
                                >
                                  {r.verdict}
                                </span>
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {/* Annual Trend Table */}
              {verDetailTab === 'annual' && verAnnual && (
                <div className="sop-table-wrap">
                  <table className="sop-table">
                    <thead>
                      <tr>
                        <th>Periode ({year})</th>
                        <th>Vintage</th>
                        <th className="center">N Pos</th>
                        <th className="num">CH Sesuai (%)</th>
                        <th className="num">CH Toleransi &le;1 (%)</th>
                        <th className="num">CH Menyimpang &ge;2 (%)</th>
                        <th className="num">SH Sesuai Total / T32 (%)</th>
                        <th className="num">SH Menyimpang / T33 (%)</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(verAnnual.periods || []).map((p) => (
                        <tr key={p.period_label}>
                          <td>{p.period_label}</td>
                          <td className="font-mono">{p.vintage_date || '-'}</td>
                          <td className="center font-mono">{p.n_stations_ch}</td>
                          <td className="num font-mono">{fmtNum(p.ch_sesuai_pct, 1)}</td>
                          <td className="num font-mono">{fmtNum(p.ch_toleransi_1_interval_pct, 1)}</td>
                          <td className="num font-mono">{fmtNum(p.ch_menyimpang_ge2_pct, 1)}</td>
                          <td className="num font-mono">{fmtNum(p.sh_sesuai_total_pct, 1)}</td>
                          <td className="num font-mono">{fmtNum(p.sh_menyimpang_pct, 1)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}
        </section>
      )}
      {/* ===================================================================== */}
      {/* SUB-VIEW 4: PEMETAAN OTOMATIS (GIS) — 150 DPI JPG & 8-BIT GEOTIFF     */}
      {/* ===================================================================== */}
      {subTab === 'pemetaan' && (
        <GisMapGeneratorPanel
          defaultYear={year}
          defaultMonth={month}
          defaultDasarian={dasarian}
          defaultDate={dailyDate}
          presetTrigger={gisPreset}
        />
      )}
    </div>
  );
}
