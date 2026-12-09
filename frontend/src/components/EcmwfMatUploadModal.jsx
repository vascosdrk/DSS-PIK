import React, { useState, useRef, useMemo } from 'react';
import {
  X,
  UploadCloud,
  FileCode2,
  CheckCircle2,
  AlertTriangle,
  Loader2,
  Trash2,
  Layers,
  SlidersHorizontal,
} from 'lucide-react';
import { API_ENDPOINTS, authFetch } from '../config';

const DAS_MAT_REGEX = /(?:tpOriDas|tpDas)[._-](\d{4})[._-](\d{2})[._-]das[._-]?([123])(?:[._-]ver[._-](\d{4})[._-](\d{2})[._-](\d{2}))?/i;
const MON_MAT_REGEX = /(?:tpOriMon|tpMon)[._-](\d{4})[._-](\d{2})(?:[._-]mon[._-]?\d+)?(?:[._-]ver[._-](\d{4})[._-](\d{2})[._-](\d{2}))?/i;
const VER_DATE_REGEX = /ver[._-](\d{4})[._-](\d{2})[._-](\d{2})/i;

export function parseMatFilenameClient(filename = '') {
  const base = String(filename || '').split(/[\\/]/).pop().trim();
  const out = {
    filename: base,
    matched: false,
    resolution: null,
    target_period: null,
    vintage_date: null,
  };
  if (!base) return out;

  const mDas = base.match(DAS_MAT_REGEX);
  if (mDas) {
    out.matched = true;
    out.resolution = 'DASARIAN';
    out.target_period = `${mDas[1]}-${mDas[2]}-das${mDas[3]}`;
    if (mDas[4]) {
      out.vintage_date = `${mDas[4]}-${mDas[5]}-${mDas[6]}`;
    }
  } else {
    const mMon = base.match(MON_MAT_REGEX);
    if (mMon) {
      out.matched = true;
      out.resolution = 'BULANAN';
      out.target_period = `${mMon[1]}-${mMon[2]}`;
      if (mMon[3]) {
        out.vintage_date = `${mMon[3]}-${mMon[4]}-${mMon[5]}`;
      }
    }
  }

  if (!out.vintage_date) {
    const mVer = base.match(VER_DATE_REGEX);
    if (mVer) {
      out.vintage_date = `${mVer[1]}-${mVer[2]}-${mVer[3]}`;
    }
  }
  return out;
}

function formatBytes(bytes) {
  if (!bytes && bytes !== 0) return '-';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export default function EcmwfMatUploadModal({ isOpen, onClose, onSuccess }) {
  const fileInputRef = useRef(null);
  const [selectedFiles, setSelectedFiles] = useState([]);
  const [modelSource, setModelSource] = useState('ECMWF-COR');
  const [showOverrides, setShowOverrides] = useState(false);
  const [overrideResolution, setOverrideResolution] = useState('');
  const [overrideTargetPeriod, setOverrideTargetPeriod] = useState('');
  const [overrideVintageDate, setOverrideVintageDate] = useState('');
  const [isDragging, setIsDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [errorMsg, setErrorMsg] = useState(null);
  const [uploadResult, setUploadResult] = useState(null);

  const parsedEntries = useMemo(
    () =>
      selectedFiles.map((file, idx) => ({
        idx,
        file,
        parsed: parseMatFilenameClient(file.name),
      })),
    [selectedFiles]
  );

  const hasUnmatchedFilename = useMemo(
    () => parsedEntries.some((e) => !e.parsed.matched || !e.parsed.vintage_date),
    [parsedEntries]
  );

  if (!isOpen) return null;

  const handleAddFiles = (fileList) => {
    const incoming = Array.from(fileList || []);
    if (!incoming.length) return;
    setErrorMsg(null);
    setUploadResult(null);

    const validMat = [];
    const invalidNames = [];
    incoming.forEach((f) => {
      if (f.name.toLowerCase().endsWith('.mat')) {
        validMat.push(f);
      } else {
        invalidNames.push(f.name);
      }
    });

    if (invalidNames.length > 0) {
      setErrorMsg(`Hanya berkas MATLAB (.mat) yang diterima. Diabaikan: ${invalidNames.join(', ')}`);
    }

    if (validMat.length > 0) {
      setSelectedFiles((prev) => {
        const existingKeys = new Set(prev.map((p) => `${p.name}::${p.size}`));
        const merged = [...prev];
        validMat.forEach((f) => {
          const key = `${f.name}::${f.size}`;
          if (!existingKeys.has(key)) {
            merged.push(f);
            existingKeys.add(key);
          }
        });
        return merged;
      });
    }
  };

  const handleRemoveFile = (idxToRemove) => {
    setSelectedFiles((prev) => prev.filter((_, i) => i !== idxToRemove));
    setErrorMsg(null);
  };

  const handleReset = () => {
    setSelectedFiles([]);
    setOverrideResolution('');
    setOverrideTargetPeriod('');
    setOverrideVintageDate('');
    setErrorMsg(null);
    setUploadResult(null);
  };

  const handleUpload = async () => {
    if (!selectedFiles.length || uploading) return;
    setUploading(true);
    setErrorMsg(null);
    setUploadResult(null);

    try {
      const formData = new FormData();
      selectedFiles.forEach((f) => {
        formData.append('files', f);
      });
      formData.append('model_source', modelSource || 'ECMWF-COR');
      if (overrideResolution.trim()) {
        formData.append('resolution', overrideResolution.trim().toUpperCase());
      }
      if (overrideTargetPeriod.trim()) {
        formData.append('target_period', overrideTargetPeriod.trim());
      }
      if (overrideVintageDate.trim()) {
        formData.append('vintage_date', overrideVintageDate.trim());
      }

      const res = await authFetch(API_ENDPOINTS.FORECAST_UPLOAD_MAT, {
        method: 'POST',
        body: formData,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `Gagal mengunggah berkas .mat (HTTP ${res.status})`);
      }

      setUploadResult(data);
      if (onSuccess) {
        onSuccess(data);
      }
    } catch (err) {
      setErrorMsg(err.message || 'Gagal memproses berkas .mat ECMWF.');
    } finally {
      setUploading(false);
    }
  };

  return (
    <div
      className="modal-backdrop-custom"
      onClick={() => !uploading && onClose()}
      role="dialog"
      aria-modal="true"
      aria-label="Upload File .mat ECMWF"
    >
      <div
        className="mat-upload-modal"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="mat-upload-header">
          <div className="mat-upload-header-left">
            <div className="mat-upload-icon-box">
              <FileCode2 size={18} />
            </div>
            <div>
              <h3 className="mat-upload-title">Upload File .mat (ECMWF 100-Ensemble)</h3>
              <p className="mat-upload-subtitle">
                Ekstraksi langsung IDW 0.005° (k=12, p=2) ke 57 Pos Hujan &amp; 80 Kecamatan Kepulauan Riau
              </p>
            </div>
          </div>
          <button
            type="button"
            className="btn-close-compact"
            onClick={() => !uploading && onClose()}
            disabled={uploading}
            title="Tutup"
            aria-label="Tutup"
          >
            <X size={18} />
          </button>
        </div>

        {/* Body */}
        <div className="mat-upload-body">
          {/* Dropzone */}
          <div
            className={`mat-dropzone ${isDragging ? 'dragging' : ''}`}
            onDragOver={(e) => {
              e.preventDefault();
              setIsDragging(true);
            }}
            onDragLeave={() => setIsDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setIsDragging(false);
              handleAddFiles(e.dataTransfer.files);
            }}
            onClick={() => fileInputRef.current?.click()}
            role="button"
            tabIndex={0}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                fileInputRef.current?.click();
              }
            }}
          >
            <input
              ref={fileInputRef}
              type="file"
              accept=".mat"
              multiple
              style={{ display: 'none' }}
              onChange={(e) => {
                handleAddFiles(e.target.files);
                e.target.value = '';
              }}
            />
            <UploadCloud size={26} className="mat-dropzone-icon" />
            <div className="mat-dropzone-title">
              Klik atau seret 1 atau beberapa berkas <code>.mat</code> ke area ini
            </div>
            <div className="mat-dropzone-hint">
              Mendukung <code>tpOriDas.YYYY.MM.das.D_ver_YYYY.MM.DD.mat</code> (Dasarian) &amp;{' '}
              <code>tpOriMon.YYYY.MM_ver_YYYY.MM.DD.mat</code> (Bulanan)
            </div>
          </div>

          {/* Model Source & Optional Manual Override Bar */}
          <div className="mat-controls-row">
            <div className="mat-control-field">
              <label htmlFor="mat-model-source">Sumber Model</label>
              <select
                id="mat-model-source"
                value={modelSource}
                onChange={(e) => setModelSource(e.target.value)}
                disabled={uploading}
              >
                <option value="ECMWF-COR">ECMWF-COR (Terkoreksi)</option>
                <option value="ECMWF-RAW">ECMWF-RAW</option>
                <option value="InaMME">InaMME</option>
              </select>
            </div>

            <button
              type="button"
              className="mat-override-toggle"
              onClick={() => setShowOverrides((v) => !v)}
              disabled={uploading}
            >
              <SlidersHorizontal size={13} />
              <span>{showOverrides || hasUnmatchedFilename ? 'Sembunyikan Override' : 'Override Metadata Manual'}</span>
            </button>
          </div>

          {(showOverrides || hasUnmatchedFilename) && (
            <div className="mat-overrides-panel">
              <div className="mat-override-grid">
                <div className="mat-control-field">
                  <label htmlFor="mat-ov-res">Resolusi (Opsional)</label>
                  <select
                    id="mat-ov-res"
                    value={overrideResolution}
                    onChange={(e) => setOverrideResolution(e.target.value)}
                    disabled={uploading}
                  >
                    <option value="">Otomatis dari Nama File</option>
                    <option value="DASARIAN">DASARIAN</option>
                    <option value="BULANAN">BULANAN</option>
                  </select>
                </div>
                <div className="mat-control-field">
                  <label htmlFor="mat-ov-tp">Periode Target (Opsional)</label>
                  <input
                    id="mat-ov-tp"
                    type="text"
                    placeholder="2026-12-das1 atau 2026-12"
                    value={overrideTargetPeriod}
                    onChange={(e) => setOverrideTargetPeriod(e.target.value)}
                    disabled={uploading}
                  />
                </div>
                <div className="mat-control-field">
                  <label htmlFor="mat-ov-vin">Tanggal Vintage (Opsional)</label>
                  <input
                    id="mat-ov-vin"
                    type="date"
                    value={overrideVintageDate}
                    onChange={(e) => setOverrideVintageDate(e.target.value)}
                    disabled={uploading}
                  />
                </div>
              </div>
            </div>
          )}

          {/* Selected Files Preview Table */}
          {parsedEntries.length > 0 && (
            <div className="mat-files-preview">
              <div className="mat-files-preview-head">
                <span>Berkas Terpilih ({parsedEntries.length})</span>
                <button
                  type="button"
                  className="mat-clear-all-btn"
                  onClick={handleReset}
                  disabled={uploading}
                >
                  Hapus Semua
                </button>
              </div>
              <div className="mat-files-table-wrap">
                <table className="mat-files-table">
                  <thead>
                    <tr>
                      <th>Nama Berkas</th>
                      <th>Resolusi</th>
                      <th>Periode Target</th>
                      <th>Vintage</th>
                      <th>Ukuran</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {parsedEntries.map(({ idx, file, parsed }) => {
                      const effRes = overrideResolution || parsed.resolution;
                      const effTp = (selectedFiles.length === 1 && overrideTargetPeriod) || parsed.target_period;
                      const effVin = overrideVintageDate || parsed.vintage_date;
                      return (
                        <tr key={`${file.name}-${idx}`}>
                          <td className="mat-fname-cell" title={file.name}>{file.name}</td>
                          <td>
                            <span className={`mat-res-tag ${effRes ? effRes.toLowerCase() : 'missing'}`}>
                              {effRes || 'Perlu Override'}
                            </span>
                          </td>
                          <td className="font-mono">{effTp || '—'}</td>
                          <td className="font-mono">{effVin || '—'}</td>
                          <td className="font-mono text-slate-500">{formatBytes(file.size)}</td>
                          <td className="text-right">
                            <button
                              type="button"
                              className="mat-remove-btn"
                              onClick={() => handleRemoveFile(idx)}
                              disabled={uploading}
                              title="Hapus berkas"
                            >
                              <Trash2 size={14} />
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* Loading Progress Banner */}
          {uploading && (
            <div className="mat-loading-banner">
              <Loader2 size={16} className="spin shrink-0" />
              <span>Mengekstrak 100-ensemble ke 57 Pos &amp; 80 Kecamatan (IDW 0.005°)...</span>
            </div>
          )}

          {/* Error Banner */}
          {errorMsg && (
            <div className="mat-error-banner">
              <AlertTriangle size={16} className="shrink-0" />
              <span>{errorMsg}</span>
            </div>
          )}

          {/* Post-Upload Summary Card */}
          {uploadResult && (
            <div className="mat-summary-card">
              <div className="mat-summary-header">
                <CheckCircle2 size={17} className="text-emerald-700 shrink-0" />
                <div>
                  <div className="mat-summary-title">
                    Ekstraksi &amp; Penyimpanan Berhasil ({uploadResult.files_processed} Berkas)
                  </div>
                  <div className="mat-summary-sub font-mono">
                    Batch: {uploadResult.batch_id} &bull; {uploadResult.total_prob_records} baris probabilitas &bull;{' '}
                    {uploadResult.total_det_records} baris deterministik &bull; {uploadResult.total_kecamatan_records} baris kecamatan
                  </div>
                </div>
              </div>

              <div className="mat-summary-list">
                {(uploadResult.files || []).map((f, i) => (
                  <div key={`${f.filename}-${i}`} className="mat-summary-item">
                    <div className="mat-summary-item-top">
                      <span className="mat-summary-fname">{f.filename}</span>
                      <div className="mat-summary-badges">
                        <span className="mat-res-tag">{f.resolution}</span>
                        <span className="mat-count-pill">
                          <Layers size={12} /> {f.stations_saved} Pos
                        </span>
                        <span className="mat-count-pill">
                          <Layers size={12} /> {f.kecamatan_saved} Kecamatan
                        </span>
                      </div>
                    </div>
                    <div className="mat-summary-metrics font-mono">
                      <span>Target: <strong>{f.target_period}</strong></span>
                      <span>Vintage: <strong>{f.vintage_date}</strong></span>
                      <span>EnsMean: <strong>{f.preview_stats?.ens_mean_min_mm}–{f.preview_stats?.ens_mean_max_mm} mm</strong></span>
                      <span>Max PB20: <strong>{f.preview_stats?.max_pb20_pct}%</strong></span>
                      <span>Max PA50: <strong>{f.preview_stats?.max_pa50_pct}%</strong></span>
                      <span>Max PA100: <strong>{f.preview_stats?.max_pa100_pct}%</strong></span>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="mat-upload-footer">
          <button
            type="button"
            className="prob-v2-btn-secondary"
            onClick={onClose}
            disabled={uploading}
          >
            Tutup
          </button>

          <button
            type="button"
            className="prob-v2-btn-primary"
            onClick={handleUpload}
            disabled={uploading || selectedFiles.length === 0}
          >
            {uploading ? (
              <>
                <Loader2 size={14} className="spin" />
                <span>Memproses IDW 0.005°...</span>
              </>
            ) : (
              <>
                <UploadCloud size={15} />
                <span>Ekstrak &amp; Simpan ({selectedFiles.length} Berkas)</span>
              </>
            )}
          </button>
        </div>
      </div>
    </div>
  );
}
