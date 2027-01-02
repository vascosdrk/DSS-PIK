import React, { useState, useEffect, useMemo, useCallback } from 'react';
import {
  X,
  UploadCloud,
  FileSpreadsheet,
  MapPin,
  CheckCircle2,
  AlertTriangle,
  AlertCircle,
  ArrowRight,
  ArrowLeft,
  Sliders,
  ShieldCheck,
  RefreshCw,
  Info,
} from 'lucide-react';
import { API_ENDPOINTS, authFetch } from '../config';
import { getCurrentDatePartsWib } from '../utils/wibTime';

const MONTHS_ID = [
  'Januari', 'Februari', 'Maret', 'April', 'Mei', 'Juni',
  'Juli', 'Agustus', 'September', 'Oktober', 'November', 'Desember',
];

const STATUS_BADGE_MAP = {
  NEW: 'bg-emerald-100 text-emerald-800 border-emerald-200',
  IDENTICAL: 'bg-slate-100 text-slate-600 border-slate-200',
  CONFLICT: 'bg-amber-100 text-amber-800 border-amber-200',
  INVALID: 'bg-rose-100 text-rose-800 border-rose-200',
  MISSING: 'bg-sky-100 text-sky-800 border-sky-200',
  TTU: 'bg-indigo-100 text-indigo-800 border-indigo-200',
};

export default function RainfallInputModal({ isOpen, onClose, onSuccess }) {
  // Wizard stages: 1=Regency, 2=Data & Period (Excel Upload), 3=Preview, 4=Result
  const [step, setStep] = useState(1);

  // Regencies & master stations
  const [regencies, setRegencies] = useState([]);
  const [regenciesLoading, setRegenciesLoading] = useState(false);
  const [selectedRegency, setSelectedRegency] = useState('');

  // Upload & Detection state
  const [selectedFiles, setSelectedFiles] = useState([]);
  const [isDragging, setIsDragging] = useState(false);
  const [detectLoading, setDetectLoading] = useState(false);
  const [detectError, setDetectError] = useState('');
  const [detectSession, setDetectSession] = useState(null);
  const [fileConfigs, setFileConfigs] = useState({});

  // Shared default period for raw files (WIB real-time)
  const wibNow = useMemo(() => getCurrentDatePartsWib(), []);
  const [sharedYear, setSharedYear] = useState(String(wibNow.year));
  const [sharedMonth, setSharedMonth] = useState(String(wibNow.month));
  const [sharedDasarian, setSharedDasarian] = useState(
    wibNow.day <= 10 ? '1' : wibNow.day <= 20 ? '2' : '3'
  );

  // Mapping Wizard modal state (inline overlay for NEEDS_MAPPING files)
  const [mappingFile, setMappingFile] = useState(null);
  const [mapProfileName, setMapProfileName] = useState('');
  const [mapOrientation, setMapOrientation] = useState('VERTICAL');
  const [mapHeaderRow, setMapHeaderRow] = useState('1');
  const [mapDateCol, setMapDateCol] = useState('1');
  const [mapStationCol, setMapStationCol] = useState('1');
  const [mapFixedStation, setMapFixedStation] = useState('');
  const [mapValueCol, setMapValueCol] = useState('2');
  const [mapSaving, setMapSaving] = useState(false);
  const [mapError, setMapError] = useState('');

  // Preview & Commit state
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState('');
  const [previewData, setPreviewData] = useState(null);
  const [previewFilter, setPreviewFilter] = useState('ALL');
  const [confirmConflicts, setConfirmConflicts] = useState(false);
  const [correctionReason, setCorrectionReason] = useState('');
  const [operatorName, setOperatorName] = useState('OPERATOR_BMKG');
  const [commitLoading, setCommitLoading] = useState(false);
  const [commitError, setCommitError] = useState('');
  const [commitResult, setCommitResult] = useState(null);

  const activeRegencyObj = useMemo(
    () => regencies.find((r) => r.code === selectedRegency) || null,
    [regencies, selectedRegency]
  );

  const loadRegencies = useCallback(async () => {
    setRegenciesLoading(true);
    try {
      const res = await authFetch(API_ENDPOINTS.RAINFALL_V2_REGENCIES);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const json = await res.json();
      setRegencies(json.regencies || []);
    } catch (err) {
      console.error('Failed to load regencies:', err);
    } finally {
      setRegenciesLoading(false);
    }
  }, []);

  useEffect(() => {
    if (isOpen) {
      loadRegencies();
      setStep(1);
      setSelectedRegency('');
      setSelectedFiles([]);
      setDetectSession(null);
      setFileConfigs({});
      setDetectError('');
      setPreviewData(null);
      setPreviewError('');
      setCommitResult(null);
      setCommitError('');
      setConfirmConflicts(false);
      setCorrectionReason('');
      setMappingFile(null);
    }
  }, [isOpen, loadRegencies]);

  // Detect uploaded files
  const handleDetectFiles = async () => {
    if (!selectedRegency || selectedFiles.length === 0) return;
    setDetectLoading(true);
    setDetectError('');
    const fd = new FormData();
    fd.append('regency_code', selectedRegency);
    selectedFiles.forEach((f) => fd.append('files', f));

    try {
      const res = await authFetch(API_ENDPOINTS.RAINFALL_V2_DETECT, { method: 'POST', body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      setDetectSession(data);
      const initCfg = {};
      (data.files || []).forEach((f) => {
        const isCumulativeLingga = f.template_kind === 'RAW_LINGGA_CUMULATIVE';
        initCfg[f.file_id] = {
          file_id: f.file_id,
          include: f.status === 'DETECTED',
          year: String(f.suggested_year || sharedYear),
          month: String(f.suggested_month || sharedMonth),
          dasarian: f.suggested_dasarian ? String(f.suggested_dasarian) : sharedDasarian,
          start_date: '',
          end_date: '',
          filter_mode: isCumulativeLingga ? 'DASARIAN' : 'RANGE',
          profile_id: f.profile_id || null,
          template_kind_override: null,
        };
      });
      setFileConfigs(initCfg);
    } catch (err) {
      setDetectError(err.message || 'Gagal mendeteksi format berkas.');
    } finally {
      setDetectLoading(false);
    }
  };

  const applySharedPeriodToRawFiles = () => {
    setFileConfigs((prev) => {
      const next = { ...prev };
      (detectSession?.files || []).forEach((f) => {
        if (f.is_raw && next[f.file_id]) {
          next[f.file_id] = {
            ...next[f.file_id],
            year: sharedYear,
            month: sharedMonth,
            dasarian: sharedDasarian,
          };
        }
      });
      return next;
    });
  };

  const handleSaveCustomProfile = async () => {
    if (!mappingFile) return;
    setMapSaving(true);
    setMapError('');
    try {
      const payload = {
        profile_name: mapProfileName || `Profil ${selectedRegency}`,
        regency_code: selectedRegency,
        structure_fingerprint: mappingFile.structure_fingerprint,
        sheet_rules: { sheet_name: mappingFile.sheetnames?.[0] || '' },
        header_config: { header_row: Number(mapHeaderRow) || 1 },
        date_config: { orientation: mapOrientation, date_col: Number(mapDateCol) || 1 },
        station_config: { station_col: Number(mapStationCol) || 1, fixed_station_id: mapFixedStation || '' },
        value_config: { value_col: Number(mapValueCol) || 2 },
        ignored_columns: [],
        symbol_mapping: {},
        operator: operatorName,
      };
      const res = await authFetch(API_ENDPOINTS.RAINFALL_V2_PROFILES, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const saved = await res.json();
      if (!res.ok) throw new Error(saved.detail || 'Gagal menyimpan profil');

      // Update file status in session so operator can immediately preview it
      setDetectSession((prev) => ({
        ...prev,
        files: prev.files.map((f) =>
          f.file_id === mappingFile.file_id
            ? { ...f, status: 'DETECTED', template_kind: 'CUSTOM_MAPPED', profile_id: saved.profile_id, template_label: `Profil: ${saved.profile_name}`, is_raw: true }
            : f
        ),
      }));
      setFileConfigs((prev) => ({
        ...prev,
        [mappingFile.file_id]: {
          ...prev[mappingFile.file_id],
          include: true,
          profile_id: saved.profile_id,
          template_kind_override: 'CUSTOM_MAPPED',
        },
      }));
      setMappingFile(null);
    } catch (err) {
      setMapError(err.message);
    } finally {
      setMapSaving(false);
    }
  };

  // Run Preview (Step 2 -> Step 3)
  const handleRunPreview = async () => {
    setPreviewLoading(true);
    setPreviewError('');
    setConfirmConflicts(false);
    setCorrectionReason('');

    try {
      const filesById = {};
      (detectSession?.files || []).forEach((f) => {
        filesById[f.file_id] = f;
      });
      const filesPayload = Object.values(fileConfigs).map((c) => {
        const meta = filesById[c.file_id] || {};
        const isCumulativeLingga = meta.template_kind === 'RAW_LINGGA_CUMULATIVE';
        const mode = isCumulativeLingga ? (c.filter_mode || 'RANGE') : null;
        return {
          ...c,
          filter_mode: mode,
          year: (meta.is_raw || mode === 'DASARIAN') ? Number(c.year) : null,
          month: (meta.is_raw || mode === 'DASARIAN') ? Number(c.month) : null,
          dasarian:
            (meta.is_raw || mode === 'DASARIAN')
              ? (c.dasarian === 'ALL' ? null : Number(c.dasarian))
              : null,
          start_date: mode === 'DASARIAN' || mode === 'ALL' ? '' : (c.start_date || ''),
          end_date: mode === 'DASARIAN' || mode === 'ALL' ? '' : (c.end_date || ''),
        };
      });
      const res = await authFetch(API_ENDPOINTS.RAINFALL_V2_PREVIEW, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          batch_session_id: detectSession.batch_session_id,
          files: filesPayload,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Gagal membuat pratinjau');
      setPreviewData(data);
      setStep(3);
    } catch (err) {
      setPreviewError(err.message);
    } finally {
      setPreviewLoading(false);
    }
  };

  // Commit (Step 3 -> Step 4)
  const handleCommit = async () => {
    setCommitLoading(true);
    setCommitError('');
    try {
      const res = await authFetch(API_ENDPOINTS.RAINFALL_V2_COMMIT, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          batch_session_id: detectSession.batch_session_id,
          confirm_conflicts: confirmConflicts,
          correction_reason: correctionReason,
          operator: operatorName,
        }),
      });
      const result = await res.json();
      if (!res.ok) throw new Error(result.detail || 'Gagal menyimpan data');
      setCommitResult(result);
      setStep(4);
      if (onSuccess) onSuccess(result);
    } catch (err) {
      setCommitError(err.message);
    } finally {
      setCommitLoading(false);
    }
  };

  const filteredPreviewRows = useMemo(() => {
    const rows = previewData?.preview_rows || [];
    if (previewFilter === 'ALL') return rows;
    return rows.filter((r) => r.change_type === previewFilter || r.obs_status === previewFilter);
  }, [previewData, previewFilter]);

  if (!isOpen) return null;

  const counts = previewData?.counts || {};
  const hasConflicts = (counts.conflict || 0) > 0;
  const canCommit =
    ((counts.new || 0) > 0 || (hasConflicts && confirmConflicts)) &&
    (!confirmConflicts || correctionReason.trim().length > 0);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 backdrop-blur-xs p-3 sm:p-4">
      <div className="bg-white rounded-xl shadow-2xl w-full max-w-4xl max-h-[92vh] flex flex-col overflow-hidden border border-slate-200">
        {/* Header */}
        <div className="flex items-center justify-between px-5 py-3.5 border-b border-slate-200 bg-slate-50/80">
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-lg bg-emerald-100 text-emerald-700 flex items-center justify-center">
              <FileSpreadsheet size={18} />
            </div>
            <div>
              <h2 className="text-sm font-bold text-slate-900 tracking-tight">Input Data Curah Hujan</h2>
              <div className="flex items-center gap-2 text-[11px] text-slate-500">
                <span>Tahap {step} / 4</span>
                {activeRegencyObj && (
                  <>
                    <span>&bull;</span>
                    <span className="font-semibold text-emerald-700">{activeRegencyObj.label}</span>
                  </>
                )}
              </div>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="ds-modal-close-circle"
            aria-label="Tutup"
          >
            <X size={16} />
          </button>
        </div>

        {/* Stepper Bar */}
        <div className="ds-wizard-stepper grid grid-cols-4 border-b border-slate-100 bg-white px-5 py-2.5 gap-2 text-[11px] font-medium">
          {['1. Wilayah', '2. Data & Periode', '3. Pratinjau', '4. Selesai'].map((lbl, idx) => {
            const num = idx + 1;
            const active = step === num;
            const done = step > num;
            return (
              <div
                key={lbl}
                className={`ds-wizard-step text-center py-1.5 rounded-full ${active ? 'is-active font-semibold' : done ? 'is-done' : 'is-idle'}`}
              >
                {lbl}
              </div>
            );
          })}
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-5 space-y-4">
          {/* STEP 1: PILIH KABUPATEN/KOTA */}
          {step === 1 && (
            <div className="space-y-3.5">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-semibold text-slate-600">Pilih Kabupaten / Kota</h3>
                <span className="text-[11px] text-slate-400">1 wilayah per sesi input</span>
              </div>
              {regenciesLoading ? (
                <div className="py-10 text-center text-xs text-slate-500">Memuat daftar wilayah...</div>
              ) : (
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                  {regencies.map((reg) => {
                    const selected = selectedRegency === reg.code;
                    return (
                      <button
                        key={reg.code}
                        type="button"
                        onClick={() => {
                          setSelectedRegency(reg.code);
                        }}
                        className={`text-left px-4 py-3.5 rounded-lg border transition-all duration-150 ${selected
                          ? 'border-emerald-600 bg-emerald-50/50 ring-1 ring-emerald-600/40 shadow-xs'
                          : 'border-slate-200 hover:border-slate-300 hover:bg-slate-50/60 bg-white'
                          }`}
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="flex items-start gap-2 min-w-0">
                            <MapPin size={14} className={`${selected ? 'text-emerald-600' : 'text-slate-400'} shrink-0 mt-0.5`} />
                            <span className="font-semibold text-[13px] text-slate-800 leading-snug">{reg.label}</span>
                          </div>
                          {selected && <CheckCircle2 size={14} className="text-emerald-600 shrink-0 mt-0.5" />}
                        </div>
                        <div className="mt-2 pl-5.5 text-[11px] text-slate-500 font-medium">
                          {reg.is_arg_group ? `${reg.stations_count} pos ARG` : `${reg.stations_count} pos master`}
                          {reg.component_breakdown?.length > 0 && (
                            <span className="block text-[10px] text-slate-400 mt-0.5">
                              {reg.component_breakdown.map((c) => `${c.master_regency} (${c.stations_count})`).join(' • ')}
                            </span>
                          )}
                        </div>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          {/* STEP 2: UPLOAD FILE EXCEL + AUTO DETECTION + PERIODE */}
          {step === 2 && (
            <div className="space-y-4">
              {selectedRegency === 'LINGGA' && (
                <div className="ds-preview-info-box rounded-xl p-3.5 text-xs flex items-start gap-2.5">
                  <Info size={15} className="shrink-0 mt-0.5 ds-info-icon" />
                  <div className="space-y-1 leading-relaxed">
                    <div className="font-semibold">Panduan Format Kabupaten Lingga (Dabo Singkep)</div>
                    <p className="text-[11px] opacity-90">
                      Mendukung ekspor <strong>Spreadsheet kumulatif multi-sheet</strong> (<code>.xlsx</code>, 1 sheet per pos: <strong>Tanggal | Pos Hujan | Curah Hujan (mm)</strong>) maupun format Lingga lama (terdeteksi otomatis).
                    </p>
                    <p className="text-[11px] opacity-85">
                      Penyaringan tanggal mengikuti periode terpilih (<strong>Rentang Tanggal / Dasarian</strong>). Sebanyak 13 sheet non-pos (<em>Verifikasi_Dasarian</em>, <em>Log_Anomali_Harian</em>, <em>Ref_*</em>, dsb.) diabaikan otomatis; kode <strong>8888</strong> dinormalisasi menjadi <strong>TTU</strong> dan <strong>9999</strong> dicatat sebagai <strong>Missing</strong>.
                    </p>
                  </div>
                </div>
              )}

              {selectedRegency === 'NATUNA' && (
                <div className="ds-preview-info-box rounded-xl p-3.5 text-xs flex items-start gap-2.5">
                  <Info size={15} className="shrink-0 mt-0.5 ds-info-icon" />
                  <div className="space-y-1 leading-relaxed">
                    <div className="font-semibold">Panduan Format Kabupaten Natuna</div>
                    <p className="text-[11px] opacity-90">
                      Mendukung matriks lebar bulanan dengan nama sheet <strong>YYMM</strong> (misal <code>2612</code> untuk Desember 2026) berheader <strong>Lokasi Pos | 1..31</strong> untuk 15 pos hujan Natuna.
                    </p>
                    <p className="text-[11px] opacity-85">
                      Kolom ringkasan (<em>Akumulasi</em>, <em>Hari Hujan</em>, <em>Terakhir hujan</em>) dan baris kosong diabaikan otomatis. Pemotongan periode mengikuti pilihan <strong>Dasarian I / II / III</strong> atau <strong>Seluruh Bulan</strong>, dengan konvensi simbol <strong>&lsquo;-&rsquo; = Tidak Hujan (HTH)</strong> dan <strong>0 = TTU</strong>.
                    </p>
                  </div>
                </div>
              )}

              {/* Dropzone */}
              <div
                onDragOver={(e) => { e.preventDefault(); setIsDragging(true); }}
                onDragLeave={() => setIsDragging(false)}
                onDrop={(e) => {
                  e.preventDefault();
                  setIsDragging(false);
                  if (e.dataTransfer.files?.length) {
                    setSelectedFiles((prev) => [...prev, ...Array.from(e.dataTransfer.files)]);
                    setDetectSession(null);
                  }
                }}
                className={`border-2 border-dashed rounded-xl p-5 text-center transition ${isDragging ? 'border-emerald-500 bg-emerald-50/60' : 'border-slate-300 bg-slate-50/50'
                  }`}
              >
                <UploadCloud size={26} className="mx-auto text-sky-600 mb-1.5" />
                <div className="text-xs font-semibold text-slate-800">
                  Seret satu atau beberapa file Excel ke sini
                </div>
                <div className="text-[11px] text-slate-500 mb-3">.xlsx atau .xlsm &bull; Maks 25 MB/file</div>
                <label className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-white border border-slate-300 text-xs font-semibold text-slate-700 hover:bg-slate-100 cursor-pointer">
                  <span>Pilih Berkas</span>
                  <input
                    type="file"
                    multiple
                    accept=".xlsx,.xlsm"
                    className="hidden"
                    onChange={(e) => {
                      if (e.target.files?.length) {
                        setSelectedFiles((prev) => [...prev, ...Array.from(e.target.files)]);
                        setDetectSession(null);
                      }
                    }}
                  />
                </label>
              </div>

              {/* Selected files chips */}
              {selectedFiles.length > 0 && (
                <div className="flex flex-wrap items-center justify-between gap-2 bg-slate-50 border border-slate-200 rounded-lg p-2.5">
                  <div className="flex flex-wrap gap-1.5">
                    {selectedFiles.map((f, i) => (
                      <span
                        key={`${f.name}-${i}`}
                        className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded bg-white border border-slate-200 text-[11px] font-mono text-slate-700"
                      >
                        <FileSpreadsheet size={12} className="text-emerald-600" />
                        {f.name}
                        <button
                          type="button"
                          onClick={() => {
                            setSelectedFiles((prev) => prev.filter((_, idx) => idx !== i));
                            setDetectSession(null);
                          }}
                          className="text-slate-400 hover:text-rose-600 font-bold"
                        >
                          &times;
                        </button>
                      </span>
                    ))}
                  </div>
                  <button
                    type="button"
                    onClick={handleDetectFiles}
                    disabled={detectLoading}
                    className="px-3.5 py-1.5 rounded-lg bg-sky-600 hover:bg-sky-700 text-white text-xs font-semibold flex items-center gap-1.5 disabled:opacity-50"
                  >
                    {detectLoading ? <RefreshCw size={13} className="animate-spin" /> : <Sliders size={13} />}
                    <span>{detectLoading ? 'Mendeteksi...' : 'Deteksi Format Otomatis'}</span>
                  </button>
                </div>
              )}

              {detectError && (
                <div className="p-3 rounded-lg bg-rose-50 border border-rose-200 text-xs text-rose-800 flex items-center gap-2">
                  <AlertCircle size={15} />
                  <span>{detectError}</span>
                </div>
              )}

              {/* Detection Results + Period Selection (ONLY shown AFTER detection) */}
              {detectSession && (
                <div className="space-y-3">
                  {/* Shared Period Bar for Raw Files */}
                  {detectSession.files.some((f) => f.is_raw && f.status === 'DETECTED') && (
                    <div className="flex flex-wrap items-center gap-2 bg-emerald-50/60 border border-emerald-200 rounded-lg p-3 text-xs">
                      <span className="font-bold text-emerald-900">Periode Bersama:</span>
                      <select
                        value={sharedMonth}
                        onChange={(e) => setSharedMonth(e.target.value)}
                        className="px-2 py-1 rounded border border-slate-300 bg-white text-xs"
                      >
                        {MONTHS_ID.map((m, idx) => (
                          <option key={m} value={idx + 1}>{m}</option>
                        ))}
                      </select>
                      <input
                        type="number"
                        value={sharedYear}
                        onChange={(e) => setSharedYear(e.target.value)}
                        className="w-20 px-2 py-1 rounded border border-slate-300 bg-white text-xs font-mono"
                      />
                      <select
                        value={sharedDasarian}
                        onChange={(e) => setSharedDasarian(e.target.value)}
                        className="px-2 py-1 rounded border border-slate-300 bg-white text-xs"
                      >
                        <option value="1">Dasarian I (1–10)</option>
                        <option value="2">Dasarian II (11–20)</option>
                        <option value="3">Dasarian III (21–Akhir)</option>
                        <option value="ALL">Seluruh Bulan</option>
                      </select>
                      <button
                        type="button"
                        onClick={applySharedPeriodToRawFiles}
                        className="px-2.5 py-1 rounded bg-emerald-700 text-white text-[11px] font-semibold hover:bg-emerald-800"
                      >
                        Terapkan ke Semua
                      </button>
                    </div>
                  )}

                  {/* Per-File Detection Cards */}
                  <div className="space-y-2.5">
                    {detectSession.files.map((f) => {
                      const cfg = fileConfigs[f.file_id] || {};
                      const isOk = f.status === 'DETECTED';
                      return (
                        <div
                          key={f.file_id}
                          className={`rounded-lg border p-3 ${isOk ? 'border-slate-200 bg-white' : 'border-amber-200 bg-amber-50/40'
                            }`}
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex items-center gap-2">
                              <input
                                type="checkbox"
                                checked={!!cfg.include}
                                disabled={!isOk}
                                onChange={(e) =>
                                  setFileConfigs((prev) => ({
                                    ...prev,
                                    [f.file_id]: { ...prev[f.file_id], include: e.target.checked },
                                  }))
                                }
                              />
                              <span className="font-mono text-xs font-bold text-slate-800">{f.filename}</span>
                              <span
                                className={`px-2 py-0.5 rounded text-[10px] font-bold ${isOk && f.is_canonical_arg !== false
                                    ? 'bg-emerald-100 text-emerald-800'
                                    : 'bg-amber-100 text-amber-800'
                                  }`}
                              >
                                {f.template_label}
                              </span>
                            </div>

                            {f.status === 'NEEDS_MAPPING' && (
                              <button
                                type="button"
                                onClick={() => {
                                  setMappingFile(f);
                                  setMapProfileName(`Profil ${selectedRegency}`);
                                  setMapError('');
                                }}
                                className="px-2.5 py-1 rounded bg-amber-600 hover:bg-amber-700 text-white text-[11px] font-semibold"
                              >
                                Buka Mapping Wizard
                              </button>
                            )}
                          </div>

                          {f.error_reason && (
                            <div className="mt-2 text-[11px] text-rose-700 flex items-start gap-1.5">
                              <AlertTriangle size={13} className="shrink-0 mt-0.5" />
                              <span>{f.error_reason}</span>
                            </div>
                          )}

                          {f.metadata_conflicts?.length > 0 && (
                            <div className="mt-2 p-2 rounded bg-amber-50 border border-amber-200 text-[11px] text-amber-900">
                              {f.metadata_conflicts.map((c, idx) => (
                                <div key={idx} className="flex items-start gap-1.5">
                                  <AlertTriangle size={13} className="shrink-0 mt-0.5 text-amber-600" />
                                  <span>{c}</span>
                                </div>
                              ))}
                            </div>
                          )}

                          {/* Cumulative Lingga Detection Summary */}
                          {isOk && f.template_kind === 'RAW_LINGGA_CUMULATIVE' && (
                            <div className="mt-2 flex flex-wrap items-center gap-2 text-[11px] text-slate-600">
                              {f.detected_date_range?.start && (
                                <span className="px-2 py-0.5 rounded-full bg-slate-100 border border-slate-200 font-mono text-[10px]">
                                  Rentang file: {f.detected_date_range.start} s/d {f.detected_date_range.end}
                                </span>
                              )}
                              {f.ignored_sheets?.length > 0 && (
                                <span className="px-2 py-0.5 rounded-full bg-slate-100 border border-slate-200 text-[10px]">
                                  {f.ignored_sheets.length} sheet non-pos diabaikan otomatis
                                </span>
                              )}
                            </div>
                          )}

                          {/* Period Controls AFTER Detection */}
                          {isOk && cfg.include && (
                            <div className="mt-2.5 pt-2.5 border-t border-slate-100 flex flex-wrap items-center gap-2 text-xs">
                              {f.template_kind === 'RAW_LINGGA_CUMULATIVE' ? (
                                <>
                                  <div className="ds-segmented inline-flex items-center text-[11px]" role="group" aria-label="Mode filter periode Lingga">
                                    {[
                                      { id: 'DASARIAN', label: 'Dasarian / Bulan' },
                                      { id: 'RANGE', label: 'Rentang Tanggal' },
                                      { id: 'ALL', label: 'Semua Tanggal' },
                                    ].map((opt) => (
                                      <button
                                        key={opt.id}
                                        type="button"
                                        onClick={() =>
                                          setFileConfigs((prev) => ({
                                            ...prev,
                                            [f.file_id]: { ...prev[f.file_id], filter_mode: opt.id },
                                          }))
                                        }
                                        className={`px-2.5 py-1 rounded-full font-medium transition ${
                                          (cfg.filter_mode || 'DASARIAN') === opt.id ? 'active font-semibold' : ''
                                        }`}
                                      >
                                        {opt.label}
                                      </button>
                                    ))}
                                  </div>

                                  {(cfg.filter_mode || 'DASARIAN') === 'DASARIAN' && (
                                    <>
                                      <select
                                        value={cfg.month}
                                        onChange={(e) =>
                                          setFileConfigs((prev) => ({
                                            ...prev,
                                            [f.file_id]: { ...prev[f.file_id], month: e.target.value },
                                          }))
                                        }
                                        className="px-2 py-1 rounded border border-slate-300 text-xs"
                                      >
                                        {MONTHS_ID.map((m, idx) => (
                                          <option key={m} value={idx + 1}>{m}</option>
                                        ))}
                                      </select>
                                      <input
                                        type="number"
                                        value={cfg.year}
                                        onChange={(e) =>
                                          setFileConfigs((prev) => ({
                                            ...prev,
                                            [f.file_id]: { ...prev[f.file_id], year: e.target.value },
                                          }))
                                        }
                                        className="w-20 px-2 py-1 rounded border border-slate-300 text-xs font-mono"
                                      />
                                      <select
                                        value={cfg.dasarian}
                                        onChange={(e) =>
                                          setFileConfigs((prev) => ({
                                            ...prev,
                                            [f.file_id]: { ...prev[f.file_id], dasarian: e.target.value },
                                          }))
                                        }
                                        className="px-2 py-1 rounded border border-slate-300 text-xs"
                                      >
                                        <option value="1">Dasarian I (1–10)</option>
                                        <option value="2">Dasarian II (11–20)</option>
                                        <option value="3">Dasarian III (21–Akhir)</option>
                                        <option value="ALL">Seluruh Bulan</option>
                                      </select>
                                    </>
                                  )}

                                  {(cfg.filter_mode || 'DASARIAN') === 'RANGE' && (
                                    <>
                                      <input
                                        type="date"
                                        value={cfg.start_date || ''}
                                        onChange={(e) =>
                                          setFileConfigs((prev) => ({
                                            ...prev,
                                            [f.file_id]: { ...prev[f.file_id], start_date: e.target.value },
                                          }))
                                        }
                                        className="px-2 py-1 rounded border border-slate-300 text-xs font-mono"
                                      />
                                      <span className="text-slate-400">s/d</span>
                                      <input
                                        type="date"
                                        value={cfg.end_date || ''}
                                        onChange={(e) =>
                                          setFileConfigs((prev) => ({
                                            ...prev,
                                            [f.file_id]: { ...prev[f.file_id], end_date: e.target.value },
                                          }))
                                        }
                                        className="px-2 py-1 rounded border border-slate-300 text-xs font-mono"
                                      />
                                    </>
                                  )}

                                  {(cfg.filter_mode || 'DASARIAN') === 'ALL' && (
                                    <span className="text-[11px] text-slate-500">
                                      Seluruh rentang tanggal kumulatif pada file akan dipratinjau (data identik di database dilewati otomatis).
                                    </span>
                                  )}
                                </>
                              ) : f.is_raw ? (
                                <>
                                  <span className="text-[11px] font-semibold text-slate-600">Periode File:</span>
                                  <select
                                    value={cfg.month}
                                    onChange={(e) =>
                                      setFileConfigs((prev) => ({
                                        ...prev,
                                        [f.file_id]: { ...prev[f.file_id], month: e.target.value },
                                      }))
                                    }
                                    className="px-2 py-1 rounded border border-slate-300 text-xs"
                                  >
                                    {MONTHS_ID.map((m, idx) => (
                                      <option key={m} value={idx + 1}>{m}</option>
                                    ))}
                                  </select>
                                  <input
                                    type="number"
                                    value={cfg.year}
                                    onChange={(e) =>
                                      setFileConfigs((prev) => ({
                                        ...prev,
                                        [f.file_id]: { ...prev[f.file_id], year: e.target.value },
                                      }))
                                    }
                                    className="w-20 px-2 py-1 rounded border border-slate-300 text-xs font-mono"
                                  />
                                  <select
                                    value={cfg.dasarian}
                                    onChange={(e) =>
                                      setFileConfigs((prev) => ({
                                        ...prev,
                                        [f.file_id]: { ...prev[f.file_id], dasarian: e.target.value },
                                      }))
                                    }
                                    className="px-2 py-1 rounded border border-slate-300 text-xs"
                                  >
                                    <option value="1">Dasarian I (1–10)</option>
                                    <option value="2">Dasarian II (11–20)</option>
                                    <option value="3">Dasarian III (21–Akhir)</option>
                                    <option value="ALL">Seluruh Bulan</option>
                                  </select>
                                </>
                              ) : (
                                <>
                                  <span className="text-[11px] font-semibold text-slate-600">Filter Rentang (Opsional):</span>
                                  <input
                                    type="date"
                                    value={cfg.start_date || ''}
                                    onChange={(e) =>
                                      setFileConfigs((prev) => ({
                                        ...prev,
                                        [f.file_id]: { ...prev[f.file_id], start_date: e.target.value },
                                      }))
                                    }
                                    className="px-2 py-1 rounded border border-slate-300 text-xs font-mono"
                                  />
                                  <span className="text-slate-400">s/d</span>
                                  <input
                                    type="date"
                                    value={cfg.end_date || ''}
                                    onChange={(e) =>
                                      setFileConfigs((prev) => ({
                                        ...prev,
                                        [f.file_id]: { ...prev[f.file_id], end_date: e.target.value },
                                      }))
                                    }
                                    className="px-2 py-1 rounded border border-slate-300 text-xs font-mono"
                                  />
                                </>
                              )}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* Inline Mapping Wizard */}
              {mappingFile && (
                <div className="rounded-xl border-2 border-amber-400 bg-amber-50/40 p-4 space-y-3">
                  <div className="flex items-center justify-between">
                    <h4 className="text-xs font-bold text-slate-900">Mapping Wizard — {mappingFile.filename}</h4>
                    <button type="button" onClick={() => setMappingFile(null)} className="text-xs text-slate-500 hover:text-slate-800">
                      Tutup
                    </button>
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5 text-xs">
                    <div>
                      <label className="block text-[11px] font-semibold text-slate-600 mb-0.5">Nama Profil</label>
                      <input value={mapProfileName} onChange={(e) => setMapProfileName(e.target.value)} className="w-full px-2 py-1 rounded border border-slate-300 bg-white" />
                    </div>
                    <div>
                      <label className="block text-[11px] font-semibold text-slate-600 mb-0.5">Orientasi Tanggal</label>
                      <select value={mapOrientation} onChange={(e) => setMapOrientation(e.target.value)} className="w-full px-2 py-1 rounded border border-slate-300 bg-white">
                        <option value="VERTICAL">Vertikal (per baris)</option>
                        <option value="HORIZONTAL">Horizontal (per kolom)</option>
                      </select>
                    </div>
                    <div>
                      <label className="block text-[11px] font-semibold text-slate-600 mb-0.5">Baris Header (1-based)</label>
                      <input type="number" value={mapHeaderRow} onChange={(e) => setMapHeaderRow(e.target.value)} className="w-full px-2 py-1 rounded border border-slate-300 bg-white" />
                    </div>
                    <div>
                      <label className="block text-[11px] font-semibold text-slate-600 mb-0.5">Kolom Tanggal / Stasiun</label>
                      <input type="number" value={mapOrientation === 'VERTICAL' ? mapDateCol : mapStationCol} onChange={(e) => (mapOrientation === 'VERTICAL' ? setMapDateCol(e.target.value) : setMapStationCol(e.target.value))} className="w-full px-2 py-1 rounded border border-slate-300 bg-white" />
                    </div>
                    {mapOrientation === 'VERTICAL' && (
                      <>
                        <div>
                          <label className="block text-[11px] font-semibold text-slate-600 mb-0.5">Kolom Nilai CH</label>
                          <input type="number" value={mapValueCol} onChange={(e) => setMapValueCol(e.target.value)} className="w-full px-2 py-1 rounded border border-slate-300 bg-white" />
                        </div>
                        <div>
                          <label className="block text-[11px] font-semibold text-slate-600 mb-0.5">Stasiun Tetap (Opsional)</label>
                          <select value={mapFixedStation} onChange={(e) => setMapFixedStation(e.target.value)} className="w-full px-2 py-1 rounded border border-slate-300 bg-white">
                            <option value="">-- Baca dari kolom --</option>
                            {(activeRegencyObj?.stations || []).map((s) => (
                              <option key={s.station_id} value={s.station_id}>{s.station_name}</option>
                            ))}
                          </select>
                        </div>
                      </>
                    )}
                  </div>

                  {mappingFile.preview_grid?.length > 0 && (
                    <div className="overflow-x-auto max-h-36 border border-slate-200 rounded bg-white">
                      <table className="w-full text-[10px] font-mono">
                        <tbody>
                          {mappingFile.preview_grid.slice(0, 8).map((row, rIdx) => (
                            <tr key={rIdx} className="border-b border-slate-100">
                              <td className="px-1.5 py-0.5 bg-slate-100 text-slate-500">{rIdx + 1}</td>
                              {row.slice(0, 10).map((cell, cIdx) => (
                                <td key={cIdx} className="px-1.5 py-0.5 border-l border-slate-100 truncate max-w-[90px]">{cell}</td>
                              ))}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}

                  {mapError && <div className="text-xs text-rose-700">{mapError}</div>}
                  <div className="flex justify-end">
                    <button
                      type="button"
                      disabled={mapSaving}
                      onClick={handleSaveCustomProfile}
                      className="px-3.5 py-1.5 rounded-lg bg-emerald-700 hover:bg-emerald-800 text-white text-xs font-semibold"
                    >
                      {mapSaving ? 'Menyimpan...' : 'Simpan Profil Mapping'}
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}

          {previewError && step === 2 && (
            <div className="p-3 rounded-lg bg-rose-50 border border-rose-200 text-xs text-rose-800 flex items-center gap-2">
              <AlertCircle size={15} />
              <span>{previewError}</span>
            </div>
          )}

          {/* STEP 3: VALIDASI & PRATINJAU */}
          {step === 3 && previewData && (
            <div className="space-y-4">
              {/* Summary Metrics */}
              <div className="grid grid-cols-3 sm:grid-cols-6 gap-2">
                {[
                  { k: 'NEW', label: 'Baru', val: counts.new || 0, cls: 'text-emerald-700 bg-emerald-50 border-emerald-200' },
                  { k: 'CONFLICT', label: 'Konflik', val: counts.conflict || 0, cls: 'text-amber-700 bg-amber-50 border-amber-200' },
                  { k: 'IDENTICAL', label: 'Identik', val: counts.identical || 0, cls: 'text-slate-600 bg-slate-50 border-slate-200' },
                  { k: 'INVALID', label: 'Invalid', val: counts.invalid || 0, cls: 'text-rose-700 bg-rose-50 border-rose-200' },
                  { k: 'TTU', label: 'TTU', val: counts.ttu || 0, cls: 'text-indigo-700 bg-indigo-50 border-indigo-200' },
                  { k: 'MISSING', label: 'Missing', val: counts.missing || 0, cls: 'text-sky-700 bg-sky-50 border-sky-200' },
                ].map((m) => (
                  <button
                    key={m.k}
                    type="button"
                    onClick={() => setPreviewFilter((prev) => (prev === m.k ? 'ALL' : m.k))}
                    className={`p-2.5 rounded-lg border text-left transition ${m.cls} ${previewFilter === m.k ? 'ring-2 ring-slate-400' : ''}`}
                  >
                    <div className="text-[10px] font-semibold uppercase opacity-80">{m.label}</div>
                    <div className="text-base font-bold font-mono">{m.val}</div>
                  </button>
                ))}
              </div>

              {/* Combined Regency Breakdown (preserves separate administrative identity in DB) */}
              {previewData.is_combined && previewData.regency_breakdown?.length > 0 && (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                  {previewData.regency_breakdown.map((rb) => (
                    <div
                      key={rb.kabupaten}
                      className="px-3 py-2 rounded-lg border border-slate-200 bg-slate-50/80 text-[11px] flex items-center justify-between gap-2"
                    >
                      <div>
                        <span className="font-bold text-slate-800">{rb.kabupaten}</span>
                        <span className="block text-[10px] text-slate-500">
                          {rb.recognized_stations_count}/{rb.expected_stations_count} pos terdeteksi &bull; {rb.records_count} observasi
                        </span>
                      </div>
                      <span
                        className={`px-2 py-0.5 rounded-full text-[10px] font-bold border ${rb.recognized_stations_count === 0
                          ? 'bg-rose-50 text-rose-700 border-rose-200'
                          : rb.missing_stations_count > 0
                            ? 'bg-amber-50 text-amber-800 border-amber-200'
                            : 'bg-emerald-50 text-emerald-700 border-emerald-200'
                          }`}
                      >
                        {rb.recognized_stations_count === 0
                          ? 'Kosong'
                          : rb.missing_stations_count > 0
                            ? 'Parsial'
                            : 'Lengkap'}
                      </span>
                    </div>
                  ))}
                </div>
              )}

              {/* ARG 5-Station Canonical Summary (only shown for Pos ARG uploads) */}
              {previewData.is_arg_group && previewData.arg_station_summary?.length > 0 && (
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
                  {previewData.arg_station_summary.map((st) => (
                    <div
                      key={st.station_id}
                      className="px-3 py-2 rounded-lg border border-slate-200 bg-slate-50/80 text-[11px] flex items-center justify-between gap-2"
                    >
                      <div className="min-w-0">
                        <span className="font-bold text-slate-800 block truncate">{st.station_name}</span>
                        <span className="block text-[10px] text-slate-500">
                          {st.present
                            ? `${st.records_count} hari (${st.valid_count} >0mm • ${st.zero_count} nol • ${st.missing_count} missing)`
                            : `${st.kabupaten} • Tidak disertakan`}
                        </span>
                        {st.date_start && (
                          <span className="block text-[10px] font-mono text-slate-400">
                            {st.date_start} s/d {st.date_end}
                          </span>
                        )}
                      </div>
                      <span
                        className={`px-2 py-0.5 rounded-full text-[10px] font-bold border shrink-0 ${st.present
                            ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                            : 'bg-slate-100 text-slate-500 border-slate-200'
                          }`}
                      >
                        {st.present ? 'Termuat' : 'Opsional'}
                      </span>
                    </div>
                  ))}
                </div>
              )}

              {/* Detected Context-Aware Value Convention Badge */}
              {previewData.value_convention_label && (
                <div className="ds-preview-info-box px-3 py-2 rounded-lg text-[11px] flex items-center gap-2 font-medium">
                  <Info size={14} className="shrink-0 ds-info-icon" />
                  <span>{previewData.value_convention_label}</span>
                </div>
              )}

              {/* Calm Informational Notes (e.g., 7/8 Lingga stations & ignored non-pos sheets) */}
              {previewData.info_notes?.length > 0 && (
                <div className="ds-preview-info-box p-2.5 rounded-lg text-[11px] space-y-1">
                  {previewData.info_notes.map((note, idx) => (
                    <div key={idx} className="flex items-start gap-1.5">
                      <Info size={13} className="shrink-0 mt-0.5 ds-info-icon" />
                      <span>{note}</span>
                    </div>
                  ))}
                </div>
              )}

              {/* Completeness & Unmapped Station QC Warnings */}
              {previewData.completeness_warnings?.length > 0 && (
                <div className="p-2.5 rounded-lg bg-amber-50 border border-amber-200 text-[11px] text-amber-900 space-y-1">
                  {previewData.completeness_warnings.map((w, idx) => (
                    <div key={idx} className="flex items-start gap-1.5">
                      <AlertTriangle size={13} className="shrink-0 mt-0.5 text-amber-600" />
                      <span>{w}</span>
                    </div>
                  ))}
                </div>
              )}

              {/* Per-file coverage summary */}
              {previewData.file_summaries?.length > 0 && (
                <div className="space-y-1.5">
                  {previewData.file_summaries.map((fs) => (
                    <div key={fs.file_id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 rounded-lg bg-slate-50 border border-slate-200 text-[11px]">
                      <span className="font-mono font-bold text-slate-800">{fs.filename}</span>
                      <div className="flex flex-wrap items-center gap-2 text-slate-600">
                        {fs.status === 'IGNORED' ? (
                          <span className="px-2 py-0.5 rounded bg-amber-100 text-amber-800 font-semibold text-[10px]">
                            Diabaikan (Non-Kanonikal)
                          </span>
                        ) : (
                          <>
                            <span>{fs.recognized_stations_count} stasiun</span>
                            <span>&bull;</span>
                            <span>{fs.records_count} observasi</span>
                          </>
                        )}
                        {fs.date_coverage?.start && (
                          <>
                            <span>&bull;</span>
                            <span className="font-mono">{fs.date_coverage.start} s/d {fs.date_coverage.end}</span>
                          </>
                        )}
                        {fs.out_of_range_count > 0 && (
                          <span className="text-slate-400">({fs.out_of_range_count} di luar rentang)</span>
                        )}
                        {fs.unmapped_stations?.length > 0 && fs.status !== 'IGNORED' && (
                          <span className="text-amber-700 font-semibold">{fs.unmapped_stations.length} pos belum cocok</span>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}

              {/* Preview Table */}
              <div className="border border-slate-200 rounded-lg overflow-hidden">
                <div className="flex items-center justify-between px-3 py-2 bg-slate-50 border-b border-slate-200 text-xs">
                  <span className="font-semibold text-slate-700">
                    Pratinjau ({filteredPreviewRows.length} / {previewData.total_preview_rows} baris)
                  </span>
                  {previewFilter !== 'ALL' && (
                    <button type="button" onClick={() => setPreviewFilter('ALL')} className="text-sky-700 hover:underline text-[11px]">
                      Reset Filter ({previewFilter})
                    </button>
                  )}
                </div>
                <div className="max-h-52 overflow-y-auto">
                  <table className="w-full text-xs">
                    <thead className="bg-white sticky top-0 border-b border-slate-200 text-slate-500 text-[11px]">
                      <tr>
                        <th className="py-1.5 px-2.5 text-center">Tanggal</th>
                        <th className="py-1.5 px-2.5 text-center">Stasiun</th>
                        <th className="py-1.5 px-2.5 text-center">Baru</th>
                        <th className="py-1.5 px-2.5 text-center">DB Lama</th>
                        <th className="py-1.5 px-2.5 text-center">Status Obs</th>
                        <th className="py-1.5 px-2.5 text-center">Kategori</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {filteredPreviewRows.slice(0, 100).map((r, i) => (
                        <tr key={i}>
                          <td className="py-1.5 px-2.5 text-center font-mono">{r.observation_date}</td>
                          <td className="py-1.5 px-2.5 text-center truncate max-w-[180px]" title={r.station_id}>{r.station_name}</td>
                          <td className="py-1.5 px-2.5 text-center font-mono font-semibold text-slate-900">
                            {r.display_value || (r.obs_status === 'OBSERVED_ZERO' ? '-' : r.obs_status === 'TTU' ? 'TTU' : (r.obs_status === 'MISSING' || r.obs_status === 'DAMAGED' || r.rainfall_mm === null) ? '9999' : `${r.rainfall_mm}`)}
                          </td>
                          <td className="py-1.5 px-2.5 text-center font-mono text-slate-500">
                            {r.old_obs_status === 'OBSERVED_ZERO'
                              ? '-'
                              : r.old_obs_status === 'TTU'
                                ? 'TTU'
                                : (r.old_obs_status === 'MISSING' || r.old_obs_status === 'DAMAGED')
                                  ? '9999'
                                  : (r.old_rainfall_mm !== null && r.old_rainfall_mm !== undefined ? `${r.old_rainfall_mm}` : '—')}
                          </td>
                          <td className="py-1.5 px-2.5 text-center font-mono text-[10px]">
                            <div>{r.obs_status}</div>
                            {r.validation_note && (
                              <div className="text-[9px] text-rose-600 font-sans leading-tight mt-0.5" title={r.validation_note}>
                                {r.validation_note}
                              </div>
                            )}
                          </td>
                          <td className="py-1.5 px-2.5 text-center">
                            <span className={`px-1.5 py-0.5 rounded border text-[10px] font-bold ${STATUS_BADGE_MAP[r.change_type] || 'bg-slate-100'}`}>
                              {r.change_type}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              {/* Operator & Conflict Approval */}
              <div className="bg-slate-50 border border-slate-200 rounded-lg p-3.5 space-y-3 text-xs">
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-[11px] font-bold text-slate-600 mb-1">Operator</label>
                    <input
                      value={operatorName}
                      onChange={(e) => setOperatorName(e.target.value)}
                      className="w-full px-2.5 py-1.5 rounded border border-slate-300 bg-white text-xs"
                    />
                  </div>
                  <div>
                    <label className="block text-[11px] font-bold text-slate-600 mb-1">
                      Alasan Koreksi {confirmConflicts ? '(Wajib)' : '(Opsional)'}
                    </label>
                    <input
                      value={correctionReason}
                      onChange={(e) => setCorrectionReason(e.target.value)}
                      placeholder="Misal: Pembaruan laporan dasarian stasiun..."
                      className="w-full px-2.5 py-1.5 rounded border border-slate-300 bg-white text-xs"
                    />
                  </div>
                </div>

                {hasConflicts && (
                  <label className="flex items-center gap-2 p-2.5 rounded border border-amber-300 bg-amber-50 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={confirmConflicts}
                      onChange={(e) => setConfirmConflicts(e.target.checked)}
                    />
                    <span className="font-semibold text-amber-900">
                      Setujui pembaruan {counts.conflict} data konflik (tercatat di audit log)
                    </span>
                  </label>
                )}
              </div>

              {commitError && (
                <div className="p-3 rounded-lg bg-rose-50 border border-rose-200 text-xs text-rose-800 flex items-center gap-2">
                  <AlertCircle size={15} />
                  <span>{commitError}</span>
                </div>
              )}
            </div>
          )}

          {/* STEP 4: HASIL */}
          {step === 4 && commitResult && (
            <div className="py-6 text-center space-y-4">
              <CheckCircle2 size={44} className="mx-auto text-emerald-600" />
              <div>
                <h3 className="text-base font-bold text-slate-900">Data Curah Hujan Tersimpan</h3>
                <p className="text-xs text-slate-600 mt-1">{commitResult.message}</p>
              </div>
              <div className="max-w-sm mx-auto bg-slate-50 border border-slate-200 rounded-lg p-3.5 text-xs space-y-1.5 text-left">
                <div className="flex justify-between"><span className="text-slate-500">Batch ID</span><span className="font-mono font-bold">{commitResult.batch_id}</span></div>
                <div className="flex justify-between"><span className="text-slate-500">Data Baru</span><span className="font-mono font-bold text-emerald-700">+{commitResult.records_added}</span></div>
                <div className="flex justify-between"><span className="text-slate-500">Koreksi</span><span className="font-mono font-bold text-amber-700">{commitResult.records_updated}</span></div>
                <div className="flex justify-between"><span className="text-slate-500">Identik Dilewati</span><span className="font-mono text-slate-600">{commitResult.records_identical_skipped}</span></div>
                {commitResult.regency_breakdown?.length > 1 && (
                  <div className="pt-2 mt-2 border-t border-slate-200 space-y-1">
                    {commitResult.regency_breakdown.map((rb) => (
                      <div key={rb.kabupaten} className="flex justify-between text-[11px]">
                        <span className="text-slate-600 font-medium">{rb.kabupaten}</span>
                        <span className="font-mono text-slate-700">
                          {rb.recognized_stations_count}/{rb.expected_stations_count} pos ({rb.records_count} obs)
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}
        </div>

        {/* Footer Actions */}
        <div className="flex items-center justify-between px-5 py-3 border-t border-slate-200 bg-slate-50/80">
          {step > 1 && step < 4 ? (
            <button
              type="button"
              onClick={() => setStep((s) => s - 1)}
              className="ds-btn-secondary flex items-center gap-1.5"
            >
              <ArrowLeft size={13} /> Kembali
            </button>
          ) : (
            <div />
          )}

          <div className="flex items-center gap-2">
            {step < 4 && (
              <button
                type="button"
                onClick={onClose}
                className="ds-btn-secondary"
              >
                Batal
              </button>
            )}

            {step === 1 && (
              <button
                type="button"
                disabled={!selectedRegency}
                onClick={() => setStep(2)}
                className="ds-btn-primary flex items-center gap-1.5 disabled:opacity-40"
              >
                Lanjut <ArrowRight size={13} />
              </button>
            )}

            {step === 2 && (
              <button
                type="button"
                disabled={
                  previewLoading ||
                  !detectSession ||
                  !Object.values(fileConfigs).some((c) => c.include)
                }
                onClick={handleRunPreview}
                className="ds-btn-primary flex items-center gap-1.5 disabled:opacity-40"
              >
                {previewLoading ? 'Memvalidasi...' : 'Pratinjau & Validasi'} <ArrowRight size={13} />
              </button>
            )}

            {step === 3 && (
              <button
                type="button"
                disabled={commitLoading || !canCommit}
                onClick={handleCommit}
                className="ds-btn-primary flex items-center gap-1.5 disabled:opacity-40"
              >
                <ShieldCheck size={14} />
                <span>{commitLoading ? 'Menyimpan...' : 'Simpan ke Database'}</span>
              </button>
            )}

            {step === 4 && (
              <button
                type="button"
                onClick={onClose}
                className="ds-btn-primary"
              >
                Selesai
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
