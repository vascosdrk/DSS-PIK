import React, { useState, useEffect, useCallback, useRef } from 'react';
import {
  AlertTriangle,
  Calendar,
  CheckCircle2,
  ClipboardEdit,
  Map as MapIcon,
  RefreshCw,
  Save,
} from 'lucide-react';
import { API_ENDPOINTS, authFetch } from '../config';

const DEFAULT_REGIONS = [
  { key: 'BINTAN', label: 'Pulau Bintan', title: 'KARTU HUJAN PULAU BINTAN', station_count: 18 },
  { key: 'KARIMUN', label: 'Karimun', title: 'KARTU HUJAN KABUPATEN KARIMUN', station_count: 7 },
  { key: 'LINGGA', label: 'Lingga', title: 'KARTU HUJAN KABUPATEN LINGGA', station_count: 7 },
  { key: 'NATUNA', label: 'Natuna', title: 'KARTU HUJAN KABUPATEN NATUNA', station_count: 15 },
  { key: 'BATAM', label: 'Kota Batam', title: 'KARTU HUJAN KOTA BATAM', station_count: 2 },
  { key: 'ANAMBAS', label: 'Anambas', title: 'KARTU HUJAN KABUPATEN KEPULAUAN ANAMBAS', station_count: 3 },
  { key: 'ARG', label: 'Pos ARG', title: 'KARTU HUJAN POS ARG', station_count: 5 },
  { key: 'ALL', label: 'Semua Wilayah', title: 'KARTU HUJAN SEMUA WILAYAH KEPULAUAN RIAU', station_count: 57 },
];

function formatLocalIsoDate(offsetDays = 0) {
  const dt = new Date();
  dt.setDate(dt.getDate() + offsetDays);
  const y = dt.getFullYear();
  const m = String(dt.getMonth() + 1).padStart(2, '0');
  const d = String(dt.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

const SHORT_MONTHS_ID = [
  'Jan', 'Feb', 'Mar', 'Apr', 'Mei', 'Jun',
  'Jul', 'Agu', 'Sep', 'Okt', 'Nov', 'Des',
];

function formatShortDateIndo(isoDate) {
  if (!isoDate || typeof isoDate !== 'string') return isoDate || '';
  const parts = isoDate.split('-');
  if (parts.length !== 3) return isoDate;
  const dayNum = parseInt(parts[2], 10);
  const monthIdx = parseInt(parts[1], 10) - 1;
  if (Number.isNaN(dayNum) || monthIdx < 0 || monthIdx > 11) return isoDate;
  return `${dayNum} ${SHORT_MONTHS_ID[monthIdx]}`;
}

function parseNumericMm(raw) {
  const txt = String(raw ?? '').trim().replace(',', '.');
  const up = txt.toUpperCase();
  if (
    !txt ||
    txt === '-' ||
    txt === '0' ||
    txt === '0.0' ||
    up === 'TTU' ||
    up === '8888' ||
    up === '8888.0' ||
    up === '9999' ||
    up === '9999.0'
  ) {
    return null;
  }
  const num = Number(txt);
  return Number.isFinite(num) ? num : null;
}

const EXTREME_TYPO_THRESHOLD_MM = 150;
const EXTREME_TOOLTIP_TEXT = 'Nilai > 150 mm — pastikan bukan salah tanda desimal';

export default function KartuHujanForm({
  isModal = false,
  selectedDate,
  onDateChange,
  onSaved,
  onOpenExtremeMap,
}) {
  const [region, setRegion] = useState('BINTAN');
  const [localDate, setLocalDate] = useState(selectedDate || formatLocalIsoDate(0));
  const [regions, setRegions] = useState(DEFAULT_REGIONS);
  const [formTitle, setFormTitle] = useState('KARTU HUJAN PULAU BINTAN');
  const [stations, setStations] = useState([]);
  const [valuesBySid, setValuesBySid] = useState({});
  const [initialValuesBySid, setInitialValuesBySid] = useState({});
  const [pendingExtremeItems, setPendingExtremeItems] = useState([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [saveError, setSaveError] = useState('');
  const [saveResult, setSaveResult] = useState(null);

  const inputRefs = useRef([]);
  const confirmDialogRef = useRef(null);

  useEffect(() => {
    if (selectedDate && selectedDate !== localDate) {
      setLocalDate(selectedDate);
    }
  }, [selectedDate]);

  const handleDateUpdate = useCallback(
    (nextDate) => {
      setLocalDate(nextDate);
      setSaveResult(null);
      setSaveError('');
      if (onDateChange) {
        onDateChange(nextDate);
      }
    },
    [onDateChange]
  );

  const fetchFormData = useCallback(async (dateStr, regKey) => {
    setLoading(true);
    setLoadError('');
    try {
      const res = await authFetch(API_ENDPOINTS.SOP_KARTU_HUJAN({ date: dateStr, region: regKey }));
      if (!res.ok) {
        const errJson = await res.json().catch(() => ({}));
        throw new Error(errJson.detail || `Gagal memuat Kartu Hujan (HTTP ${res.status})`);
      }
      const data = await res.json();
      setFormTitle(data.form_title || 'KARTU HUJAN');
      if (Array.isArray(data.regions) && data.regions.length > 0) {
        setRegions(data.regions);
      }
      const list = Array.isArray(data.stations) ? data.stations : [];
      setStations(list);
      const nextVals = {};
      list.forEach((st) => {
        nextVals[st.station_id] = st.raw_value ?? '';
      });
      setValuesBySid(nextVals);
      setInitialValuesBySid(nextVals);
    } catch (err) {
      setLoadError(err.message || 'Gagal memuat form Kartu Hujan');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchFormData(localDate, region);
  }, [localDate, region, fetchFormData]);

  const handleInputChange = (sid, val) => {
    setValuesBySid((prev) => ({ ...prev, [sid]: val }));
    if (saveError) setSaveError('');
  };

  const handleKeyDown = (idx, e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      const nextInput = inputRefs.current[idx + 1];
      if (nextInput) {
        nextInput.focus();
        nextInput.select?.();
      }
    }
  };

  const executeSave = useCallback(async () => {
    setSaving(true);
    setSaveError('');
    setSaveResult(null);

    try {
      const entries = stations.map((st) => ({
        station_id: st.station_id,
        raw_value: valuesBySid[st.station_id] ?? '',
      }));

      const res = await authFetch(API_ENDPOINTS.SOP_KARTU_HUJAN_SAVE, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          date: localDate,
          entries,
        }),
      });

      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `Gagal menyimpan Kartu Hujan (HTTP ${res.status})`);
      }

      setSaveResult(data);
      await fetchFormData(localDate, region);
      if (onSaved) {
        onSaved(localDate, data);
      }
    } catch (err) {
      setSaveError(err.message || 'Gagal menyimpan data Kartu Hujan');
    } finally {
      setSaving(false);
    }
  }, [stations, valuesBySid, localDate, region, fetchFormData, onSaved]);

  const closeExtremeConfirmDialog = useCallback((focusFirstFlagged = false) => {
    const firstFlaggedIdx =
      focusFirstFlagged && pendingExtremeItems.length > 0 ? pendingExtremeItems[0].rowIndex : -1;
    const dlg = confirmDialogRef.current;
    if (dlg && dlg.open) {
      dlg.close();
    }
    setPendingExtremeItems([]);
    if (firstFlaggedIdx >= 0) {
      window.setTimeout(() => {
        const el = inputRefs.current[firstFlaggedIdx];
        if (el) {
          el.focus();
          el.select?.();
        }
      }, 30);
    }
  }, [pendingExtremeItems]);

  const handleConfirmExtremeSave = useCallback(async () => {
    const dlg = confirmDialogRef.current;
    if (dlg && dlg.open) {
      dlg.close();
    }
    setPendingExtremeItems([]);
    await executeSave();
  }, [executeSave]);

  const handleSubmit = async (e) => {
    e.preventDefault();
    const flagged = [];
    stations.forEach((st, idx) => {
      const curRaw = String(valuesBySid[st.station_id] ?? '').trim();
      const prevRaw = String(initialValuesBySid[st.station_id] ?? '').trim();
      if (curRaw === prevRaw) return;
      const numVal = parseNumericMm(curRaw);
      if (numVal !== null && numVal > EXTREME_TYPO_THRESHOLD_MM) {
        flagged.push({
          station_id: st.station_id,
          station_name: st.station_name,
          date: localDate,
          date_short: formatShortDateIndo(localDate),
          value_mm: numVal,
          raw_value: curRaw,
          rowIndex: idx,
        });
      }
    });

    if (flagged.length > 0) {
      setPendingExtremeItems(flagged);
      const dlg = confirmDialogRef.current;
      if (dlg && !dlg.open && typeof dlg.showModal === 'function') {
        dlg.showModal();
      }
      return;
    }

    await executeSave();
  };

  const filledCount = stations.reduce(
    (acc, st) => acc + (String(valuesBySid[st.station_id] ?? '').trim() !== '' ? 1 : 0),
    0
  );

  return (
    <section
      className={isModal ? 'kh-panel-modal' : 'sop-panel kh-panel'}
      aria-label="Kartu Hujan Manual Input"
    >
      <div className="sop-panel-head">
        <div>
          <div className="kh-eyebrow">
            <ClipboardEdit size={13} />
            <span>KARTU HUJAN MULTI-WILAYAH</span>
          </div>
          <h3 className="kh-title">{formTitle}</h3>
        </div>

        <div className="sop-control-row">
          <div className="kh-date-group">
            <label className="sop-inline-label">
              <Calendar size={14} />
              <span>Tanggal:</span>
              <input
                type="date"
                className="sop-input"
                value={localDate}
                onChange={(e) => handleDateUpdate(e.target.value)}
                aria-label="Tanggal Kartu Hujan"
              />
            </label>
            <button
              type="button"
              className="sop-btn-secondary kh-quick-date"
              onClick={() => handleDateUpdate(formatLocalIsoDate(-1))}
            >
              H-1
            </button>
            <button
              type="button"
              className="sop-btn-secondary kh-quick-date"
              onClick={() => handleDateUpdate(formatLocalIsoDate(0))}
            >
              Hari Ini
            </button>
          </div>
          <button
            type="button"
            className="sop-btn-secondary"
            onClick={() => fetchFormData(localDate, region)}
            disabled={loading}
          >
            <RefreshCw size={14} />
            <span>Muat</span>
          </button>
        </div>
      </div>

      {/* Region Selector Pills */}
      <div className="kh-region-pills" role="tablist" aria-label="Pilih Wilayah Kartu Hujan">
        {regions.map((rm) => (
          <button
            key={rm.key}
            type="button"
            role="tab"
            aria-selected={region === rm.key}
            className={`kh-region-pill ${region === rm.key ? 'active' : ''}`}
            onClick={() => {
              setRegion(rm.key);
              setSaveResult(null);
              setSaveError('');
            }}
          >
            <span>{rm.label}</span>
            <span className="kh-pill-count font-mono">({rm.station_count})</span>
          </button>
        ))}
      </div>

      {/* Inline Hint Bar */}
      <div className="kh-hint-bar">
        <span>
          <code>Angka (mm)</code>
          &nbsp;&middot;&nbsp; <code>-</code> = Hari Tanpa Hujan (HTH)
          &nbsp;&middot;&nbsp; <code>0</code> / <code>TTU</code> / <code>8888</code> = TTU
          &nbsp;&middot;&nbsp; <code>9999</code> = Missing
        </span>
        <span className="kh-filled-meta font-mono">
          Terisi: {filledCount}/{stations.length} pos
        </span>
      </div>

      {loadError && (
        <div className="sop-error-banner" role="alert">
          <AlertTriangle size={15} />
          <span>{loadError}</span>
        </div>
      )}

      {saveError && (
        <div className="sop-error-banner" role="alert">
          <AlertTriangle size={15} />
          <span>{saveError}</span>
        </div>
      )}

      {saveResult && (
        <div
          className={`sop-alert-banner ${
            saveResult.extreme_alert ? 'sop-alert-danger' : 'sop-alert-ok'
          }`}
          role="status"
        >
          {saveResult.extreme_alert ? <AlertTriangle size={17} /> : <CheckCircle2 size={17} />}
          <div style={{ flex: 1 }}>
            <strong>{saveResult.message}</strong>
            {saveResult.extreme_alert && (
              <div className="sop-alert-detail">{saveResult.extreme_message}</div>
            )}
          </div>
          {saveResult.extreme_alert && onOpenExtremeMap && (
            <button
              type="button"
              className="sop-btn-danger"
              onClick={() => onOpenExtremeMap(localDate)}
            >
              <MapIcon size={14} />
              <span>Buat Peta Harian Ekstrem</span>
            </button>
          )}
        </div>
      )}

      {/* 2-Column Vertical Form Grid */}
      <form onSubmit={handleSubmit} className="kh-form">
        {loading ? (
          <div className="sop-loading">Memuat daftar pos Kartu Hujan...</div>
        ) : (
          <div className="kh-grid-wrap">
            <div className="kh-grid-header">
              <span>No. &amp; Nama Pos Hujan ({region === 'ALL' ? '57 Pos Kanonis' : `${stations.length} Pos`})</span>
              <span>Curah Hujan (mm / - / 0 / TTU / 9999)</span>
            </div>
            <div className="kh-grid-body">
              {stations.map((st, idx) => {
                const curVal = valuesBySid[st.station_id] ?? '';
                const parsedNum = parseNumericMm(curVal);
                const isExtremeInput = parsedNum !== null && parsedNum > EXTREME_TYPO_THRESHOLD_MM;
                return (
                  <div
                    key={st.station_id}
                    className={`kh-row ${isExtremeInput ? 'kh-row-extreme' : ''}`}
                  >
                    <label
                      htmlFor={`kh-input-${st.station_id}`}
                      className="kh-station-label"
                    >
                      <span
                        className="kh-region-swatch"
                        style={{ backgroundColor: `#${st.region_fill_hex || 'E2E8F0'}` }}
                        aria-hidden="true"
                      />
                      <span className="kh-row-num font-mono">{idx + 1}.</span>
                      <span className="kh-station-name">{st.station_name}</span>
                      {st.is_arg && <span className="sop-badge sop-badge-muted">ARG</span>}
                      <span className="kh-station-id font-mono">{st.station_id}</span>
                    </label>
                    <div className="kh-input-cell">
                      <input
                        id={`kh-input-${st.station_id}`}
                        ref={(el) => {
                          inputRefs.current[idx] = el;
                        }}
                        type="text"
                        inputMode="decimal"
                        autoComplete="off"
                        className={`kh-input font-mono ${isExtremeInput ? 'kh-input-extreme' : ''}`}
                        title={isExtremeInput ? EXTREME_TOOLTIP_TEXT : undefined}
                        placeholder="—"
                        value={curVal}
                        onChange={(e) => handleInputChange(st.station_id, e.target.value)}
                        onKeyDown={(e) => handleKeyDown(idx, e)}
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}

        <div className="kh-footer-bar">
          <div className="kh-footer-note">
            Hanya kolom yang diisi yang akan disimpan/diperbarui; pos kosong dibiarkan utuh.
          </div>
          <button
            type="submit"
            className="sop-btn-primary kh-submit-btn"
            disabled={saving || loading || stations.length === 0}
          >
            <Save size={15} />
            <span>{saving ? 'Menyimpan...' : 'SIMPAN'}</span>
          </button>
        </div>
      </form>

      {/* Soft-Warning Confirmation Modal for Extreme Rainfall (> 150 mm) */}
      <dialog
        ref={confirmDialogRef}
        className="kh-confirm-dialog"
        aria-labelledby="kh-extreme-confirm-title"
        onCancel={() => setPendingExtremeItems([])}
      >
        <div className="kh-confirm-card">
          <div className="kh-confirm-head">
            <div className="kh-confirm-icon" aria-hidden="true">
              <AlertTriangle size={20} />
            </div>
            <h1 id="kh-extreme-confirm-title" className="kh-confirm-title">
              Konfirmasi Nilai Curah Hujan Ekstrem (&gt; 150 mm)
            </h1>
          </div>

          <p className="kh-confirm-desc">
            Terdapat <strong>{pendingExtremeItems.length}</strong> nilai hujan harian melebihi 150 mm (
            {pendingExtremeItems
              .slice(0, 3)
              .map((it) => `${it.station_name}, ${it.date_short}: ${it.value_mm} mm`)
              .join('; ')}
            {pendingExtremeItems.length > 3 ? `, +${pendingExtremeItems.length - 3} pos lainnya` : ''}
            ). Pastikan bukan kesalahan tanda desimal sebelum menyimpan.
          </p>

          {pendingExtremeItems.length > 0 && (
            <ul className="kh-confirm-list">
              {pendingExtremeItems.map((it) => (
                <li key={`${it.station_id}-${it.date}`} className="kh-confirm-item">
                  <span className="kh-confirm-stn">{it.station_name}</span>
                  <span className="kh-confirm-date font-mono">{it.date_short}</span>
                  <span className="kh-confirm-val font-mono">{it.value_mm} mm</span>
                </li>
              ))}
            </ul>
          )}

          <div className="kh-confirm-actions">
            <button
              type="button"
              autoFocus
              className="sop-btn-secondary"
              onClick={() => closeExtremeConfirmDialog(true)}
            >
              Periksa Ulang
            </button>
            <button
              type="button"
              className="sop-btn-danger"
              disabled={saving}
              onClick={handleConfirmExtremeSave}
            >
              Ya, Nilai Sudah Benar — Simpan
            </button>
          </div>
        </div>
      </dialog>
    </section>
  );
}
