import React, { useState, useEffect, useMemo } from 'react';
import {
  X,
  CheckCircle2,
  AlertOctagon,
  AlertTriangle,
  Users,
  Sparkles,
  Layers,
  Award,
} from 'lucide-react';
import { API_ENDPOINTS, authFetch } from '../../config';

const CATEGORY_ORDER = ['HARIAN', 'DASARIAN', 'BULANAN', 'MUSIMAN'];
const CATEGORY_LABELS = {
  HARIAN: 'Harian',
  DASARIAN: 'Dasarian',
  BULANAN: 'Bulanan',
  MUSIMAN: 'Musiman',
};

function resolveDefaultRefDate(category, entryDateStr) {
  if (!entryDateStr) return '';
  const [y, m, d] = entryDateStr.split('-').map(Number);
  const cat = (category || 'HARIAN').toUpperCase();
  if (cat === 'HARIAN') return entryDateStr;
  if (cat === 'DASARIAN') {
    const anchor = d >= 21 ? 21 : d >= 11 ? 11 : 1;
    return `${y}-${String(m).padStart(2, '0')}-${String(anchor).padStart(2, '0')}`;
  }
  if (cat === 'BULANAN') {
    return `${y}-${String(m).padStart(2, '0')}-01`;
  }
  return entryDateStr;
}

function diffDaysIso(dateA, dateB) {
  if (!dateA || !dateB) return 0;
  const a = new Date(`${dateA}T00:00:00Z`);
  const b = new Date(`${dateB}T00:00:00Z`);
  return Math.round((a.getTime() - b.getTime()) / 86400000);
}

function previewActivityScore(activity, entryDateStr, status, referenceDateStr, excludeFromKpi) {
  const st = (status || 'SELESAI').toUpperCase();
  const cat = (activity?.category || 'HARIAN').toUpperCase();
  const effRef = referenceDateStr || resolveDefaultRefDate(cat, entryDateStr);
  const delta = diffDaysIso(entryDateStr, effRef);
  const dayNum = cat === 'BULANAN' ? delta + 1 : Math.max(0, delta);

  if (st === 'KENDALA') {
    return {
      score: excludeFromKpi ? null : 0,
      label: excludeFromKpi ? 'FM' : '0%',
      tone: excludeFromKpi ? 'tone-neutral' : 'tone-danger',
    };
  }

  const scoringType = (activity?.scoring_type || 'STRICT').toUpperCase();
  const dl = Number(activity?.deadline_days || 0);
  const cfg = activity?.scoring_config || {};
  let score = 100;

  if (scoringType === 'STRICT') {
    const metric = cat === 'BULANAN' ? dayNum : Math.max(0, delta);
    score = metric <= dl ? 100 : 0;
  } else if (scoringType === 'TIERED') {
    const d = Math.max(0, delta);
    if (d <= 0) score = 100;
    else if (cfg[String(d)] !== undefined) score = Number(cfg[String(d)]);
    else score = Number(cfg.default || 0);
  } else if (scoringType === 'PROGRESSIVE_RATIO') {
    const cutoff = cfg.cutoff_day !== undefined ? Number(cfg.cutoff_day) : null;
    const metric = cat === 'BULANAN' ? dayNum : Math.max(0, delta);
    if (metric <= dl) score = 100;
    else if (cutoff !== null && metric > cutoff) score = 0;
    else if (metric <= 0) score = 100;
    else score = Math.round((dl / metric) * 10000) / 100;
  }

  return {
    score,
    label: `${score % 1 === 0 ? score.toFixed(0) : score.toFixed(1)}%`,
    tone: score >= 100 ? 'tone-emerald' : score > 0 ? 'tone-amber' : 'tone-danger',
  };
}

export default function LogbookBulkFillModal({
  isOpen,
  onClose,
  initialDate,
  activities = [],
  personnel = [],
  entryLookup = {},
  onDutyByDate = {},
  shiftsByDate = {},
  onDutyMonthIds = [],
  kendalaCategories = ['AWOS OFF', 'Web Error', 'Proses Perencanaan', 'Jaringan/Server', 'Lainnya'],
  onSaved,
}) {
  const [entryDate, setEntryDate] = useState(initialDate || new Date().toISOString().slice(0, 10));
  const [referenceDate, setReferenceDate] = useState('');
  const [status, setStatus] = useState('SELESAI');
  const [selectedActivityIds, setSelectedActivityIds] = useState(() =>
    activities.filter((a) => a.category === 'HARIAN').map((a) => a.id)
  );
  const [overwriteExisting, setOverwriteExisting] = useState(false);
  const [selectedPersonnelIds, setSelectedPersonnelIds] = useState(() => {
    const initOnDuty = onDutyByDate?.[initialDate] || [];
    return initOnDuty.map((p) => p.id);
  });
  const [evidenceNote, setEvidenceNote] = useState('');
  const [kendalaCategory, setKendalaCategory] = useState(kendalaCategories[0] || 'AWOS OFF');
  const [kendalaNote, setKendalaNote] = useState('');
  const [excludeFromKpi, setExcludeFromKpi] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState(null);

  const onDutyOnDate = useMemo(() => onDutyByDate?.[entryDate] || [], [onDutyByDate, entryDate]);
  const shiftsOnDate = useMemo(() => shiftsByDate?.[entryDate] || {}, [shiftsByDate, entryDate]);
  const onDutyIdSet = useMemo(() => new Set(onDutyOnDate.map((p) => p.id)), [onDutyOnDate]);

  useEffect(() => {
    const onKeyDown = (e) => {
      if (e.key === 'Escape' && !submitting) onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [onClose, submitting]);

  const handleChangeEntryDate = (nextDate) => {
    setEntryDate(nextDate);
    const nextOnDuty = onDutyByDate?.[nextDate] || [];
    if (nextOnDuty.length > 0) {
      setSelectedPersonnelIds(nextOnDuty.map((p) => p.id));
    }
  };

  const groupedActivities = useMemo(() => {
    const map = { HARIAN: [], DASARIAN: [], BULANAN: [], MUSIMAN: [] };
    activities.forEach((a) => {
      if (map[a.category]) map[a.category].push(a);
    });
    return CATEGORY_ORDER.filter((c) => map[c].length > 0).map((c) => ({
      cat: c,
      label: CATEGORY_LABELS[c] || c,
      items: map[c],
    }));
  }, [activities]);

  const toggleActivity = (aid) => {
    setSelectedActivityIds((prev) =>
      prev.includes(aid) ? prev.filter((id) => id !== aid) : [...prev, aid]
    );
  };

  const togglePerson = (pid) => {
    setSelectedPersonnelIds((prev) =>
      prev.includes(pid) ? prev.filter((id) => id !== pid) : [...prev, pid]
    );
  };

  const applyPreset = (presetKey) => {
    let ids = [];
    if (presetKey === 'HARIAN_H0') {
      ids = activities.filter((a) => a.category === 'HARIAN').map((a) => a.id);
    } else if (presetKey === 'DAS_H0') {
      ids = activities
        .filter((a) => a.category === 'DASARIAN' && Number(a.deadline_days) === 0)
        .map((a) => a.id);
    } else if (presetKey === 'DAS_H1_H2') {
      ids = activities
        .filter(
          (a) =>
            a.category === 'DASARIAN' &&
            (Number(a.deadline_days) === 1 || Number(a.deadline_days) === 2)
        )
        .map((a) => a.id);
    } else if (presetKey === 'DAS_H3') {
      ids = activities
        .filter((a) => a.category === 'DASARIAN' && Number(a.deadline_days) === 3)
        .map((a) => a.id);
    } else if (presetKey === 'BULANAN_ALL') {
      ids = activities.filter((a) => a.category === 'BULANAN').map((a) => a.id);
    } else if (presetKey === 'KPI_ONLY') {
      ids = activities.filter((a) => a.is_kpi_utama).map((a) => a.id);
    } else if (presetKey === 'CLEAR') {
      ids = [];
    }
    setSelectedActivityIds(ids);
  };

  const existingSelectedCount = useMemo(
    () =>
      selectedActivityIds.filter((aid) => Boolean(entryLookup[`${aid}::${entryDate}`])).length,
    [selectedActivityIds, entryLookup, entryDate]
  );

  const handleSubmit = async (e) => {
    e.preventDefault();
    setErrorMsg(null);
    if (selectedActivityIds.length === 0) {
      setErrorMsg('Pilih minimal satu kegiatan untuk diisi sekaligus.');
      return;
    }
    if (status === 'SELESAI' && selectedPersonnelIds.length === 0) {
      setErrorMsg('Pilih minimal satu petugas pelaksana untuk status Selesai.');
      return;
    }
    setSubmitting(true);
    try {
      const res = await authFetch(API_ENDPOINTS.LOGBOOK_ENTRIES_BULK, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          entry_date: entryDate,
          activity_ids: selectedActivityIds,
          status,
          personnel_ids: selectedPersonnelIds,
          reference_date: referenceDate || null,
          evidence_note: evidenceNote.trim() || null,
          kendala_category: status === 'KENDALA' ? kendalaCategory : null,
          kendala_note: status === 'KENDALA' ? kendalaNote.trim() || null : null,
          exclude_from_kpi: status === 'KENDALA' ? excludeFromKpi : false,
          overwrite_existing: overwriteExisting,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      const parts = [];
      if (data.created_count > 0) parts.push(`${data.created_count} baru`);
      if (data.updated_count > 0) parts.push(`${data.updated_count} diperbarui`);
      if (data.skipped_count > 0) parts.push(`${data.skipped_count} sudah terisi dilewati`);
      onSaved(
        `Isi sekaligus (${entryDate}) selesai: ${parts.join(', ') || '0 entri berubah'}.`
      );
    } catch (err) {
      setErrorMsg(err.message);
    } finally {
      setSubmitting(false);
    }
  };

  if (!isOpen) return null;

  return (
    <div
      className="logbook-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Isi Sekaligus Entri Logbook"
      onClick={(e) => {
        if (e.target === e.currentTarget && !submitting) onClose();
      }}
    >
      <form className="logbook-modal-shell logbook-modal-lg" onSubmit={handleSubmit}>
        <div className="logbook-modal-header">
          <div>
            <div className="logbook-modal-badges">
              <span className="logbook-cat-pill">
                <Layers size={11} /> Isi Sekaligus
              </span>
              <span className="logbook-date-pill tabular-nums">{entryDate}</span>
            </div>
            <h3 className="logbook-modal-title">Isi Beberapa Kegiatan Sekaligus</h3>
            <p className="logbook-modal-subtitle">
              Pilih preset batas waktu atau centang kegiatan target. Skor ketepatan waktu dihitung otomatis per kegiatan.
            </p>
          </div>
          <button
            type="button"
            className="logbook-modal-close"
            onClick={onClose}
            aria-label="Tutup dialog"
          >
            <X size={16} />
          </button>
        </div>

        <div className="logbook-modal-body">
          {errorMsg && (
            <div className="logbook-error-banner" role="alert">
              <AlertTriangle size={15} />
              <span>{errorMsg}</span>
            </div>
          )}

          {/* Date, Reference Date & Status Switch */}
          <div className="logbook-three-col">
            <div className="logbook-form-group">
              <label className="logbook-field-label" htmlFor="bulk-entry-date">
                Tanggal Pengisian
              </label>
              <input
                id="bulk-entry-date"
                type="date"
                required
                className="logbook-input tabular-nums"
                value={entryDate}
                onChange={(e) => handleChangeEntryDate(e.target.value)}
              />
            </div>

            <div className="logbook-form-group">
              <label className="logbook-field-label" htmlFor="bulk-ref-date">
                Tanggal Acuan (H0) — Opsional
              </label>
              <input
                id="bulk-ref-date"
                type="date"
                className="logbook-input tabular-nums"
                value={referenceDate}
                onChange={(e) => setReferenceDate(e.target.value)}
              />
            </div>

            <div className="logbook-form-group">
              <label className="logbook-field-label">Status Pelaksanaan</label>
              <div className="ds-segmented" role="radiogroup" aria-label="Status Isi Sekaligus">
                <button
                  type="button"
                  className={`ds-segmented-btn ${status === 'SELESAI' ? 'active' : ''}`}
                  onClick={() => setStatus('SELESAI')}
                >
                  <CheckCircle2 size={13} />
                  <span>Selesai</span>
                </button>
                <button
                  type="button"
                  className={`ds-segmented-btn ${status === 'KENDALA' ? 'active' : ''}`}
                  onClick={() => setStatus('KENDALA')}
                >
                  <AlertOctagon size={13} />
                  <span>Kendala</span>
                </button>
              </div>
            </div>
          </div>

          {/* Quick Preset Chips */}
          <div className="logbook-form-group">
            <label className="logbook-field-label">Preset Cepat Berdasarkan Kategori / Deadline</label>
            <div className="logbook-bulk-presets">
              {[
                { key: 'HARIAN_H0', label: 'Semua Harian (H0)' },
                { key: 'DAS_H0', label: 'Dasarian DL H0' },
                { key: 'DAS_H1_H2', label: 'Dasarian DL H+1 / H+2' },
                { key: 'DAS_H3', label: 'Dasarian DL H+3' },
                { key: 'BULANAN_ALL', label: 'Bulanan (Semua)' },
                { key: 'KPI_ONLY', label: 'KPI Utama Saja' },
                { key: 'CLEAR', label: 'Kosongkan Pilihan' },
              ].map((pr) => (
                <button
                  key={pr.key}
                  type="button"
                  className="logbook-quick-chip"
                  onClick={() => applyPreset(pr.key)}
                >
                  <span>{pr.label}</span>
                </button>
              ))}
            </div>
          </div>

          {/* Grouped Activity Checklist with Live Per-Activity Score Preview */}
          <div className="logbook-form-group">
            <div className="logbook-group-header">
              <label className="logbook-field-label">
                Daftar Kegiatan ({selectedActivityIds.length} dipilih)
              </label>
              <label className="logbook-checkbox-row logbook-overwrite-inline">
                <input
                  type="checkbox"
                  checked={overwriteExisting}
                  onChange={(e) => setOverwriteExisting(e.target.checked)}
                />
                <span>
                  Timpa entri yang sudah terisi
                  {existingSelectedCount > 0 ? ` (${existingSelectedCount} sel terisi)` : ''}
                </span>
              </label>
            </div>

            <div className="logbook-bulk-list">
              {groupedActivities.map((grp) => (
                <div key={grp.cat} className="logbook-bulk-group">
                  <div className="logbook-bulk-group-hdr">{grp.label}</div>
                  {grp.items.map((act) => {
                    const checked = selectedActivityIds.includes(act.id);
                    const hasExisting = Boolean(entryLookup[`${act.id}::${entryDate}`]);
                    const sc = previewActivityScore(
                      act,
                      entryDate,
                      status,
                      referenceDate,
                      excludeFromKpi
                    );
                    return (
                      <label
                        key={act.id}
                        className={`logbook-bulk-row ${checked ? 'is-selected' : ''}`}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleActivity(act.id)}
                        />
                        <span className="logbook-bulk-code tabular-nums">{act.code}</span>
                        <span className="logbook-bulk-desc">
                          {act.description}
                          {act.is_kpi_utama && (
                            <span className="logbook-kpi-badge">
                              <Award size={10} /> KPI
                            </span>
                          )}
                        </span>
                        {hasExisting && (
                          <span className="logbook-bulk-existing-badge">Sudah Terisi</span>
                        )}
                        <span className="logbook-dl-pill">{act.deadline_label}</span>
                        <span className={`logbook-bulk-score ${sc.tone} tabular-nums`}>
                          {sc.label}
                        </span>
                      </label>
                    );
                  })}
                </div>
              ))}
            </div>
          </div>

          {/* Smart Personnel Picker */}
          <div className="logbook-form-group">
            <div className="logbook-group-header">
              <label className="logbook-field-label">
                <Users size={14} />
                <span>Petugas Pelaksana ({selectedPersonnelIds.length} dipilih)</span>
              </label>
              <div className="logbook-prefill-actions">
                <button
                  type="button"
                  className="logbook-quick-chip"
                  onClick={() => setSelectedPersonnelIds(onDutyOnDate.map((p) => p.id))}
                >
                  <Sparkles size={12} />
                  <span>On-Duty Hari Ini</span>
                </button>
                <button
                  type="button"
                  className="logbook-quick-chip"
                  onClick={() =>
                    setSelectedPersonnelIds(
                      onDutyMonthIds?.length ? [...onDutyMonthIds] : personnel.map((p) => p.id)
                    )
                  }
                >
                  <span>On-Duty Bulan Ini</span>
                </button>
                <button
                  type="button"
                  className="logbook-quick-chip"
                  onClick={() => setSelectedPersonnelIds(personnel.map((p) => p.id))}
                >
                  <span>Semua Tim API</span>
                </button>
              </div>
            </div>

            <div className="logbook-personnel-grid">
              {personnel.map((p) => {
                const isSelected = selectedPersonnelIds.includes(p.id);
                const isOnDuty = onDutyIdSet.has(p.id);
                const shiftCode = shiftsOnDate?.[String(p.id)] || '';
                return (
                  <button
                    key={p.id}
                    type="button"
                    className={`logbook-person-chip ${isSelected ? 'selected' : ''} ${
                      isOnDuty ? 'is-onduty' : ''
                    }`}
                    onClick={() => togglePerson(p.id)}
                    title={p.full_name}
                  >
                    <span className="logbook-person-name">
                      {p.short_name} {p.initials ? `(${p.initials})` : ''}
                    </span>
                    {shiftCode && (
                      <span className={`logbook-shift-mini shift-${shiftCode.toLowerCase()}`}>
                        {shiftCode}
                      </span>
                    )}
                    {isOnDuty && <span className="logbook-onduty-tag">On Duty</span>}
                  </button>
                );
              })}
            </div>
          </div>

          {/* Evidence Note */}
          <div className="logbook-form-group">
            <label className="logbook-field-label" htmlFor="bulk-evidence">
              Bukti Dukung / Catatan Bersama (Opsional)
            </label>
            <input
              id="bulk-evidence"
              type="text"
              className="logbook-input"
              value={evidenceNote}
              onChange={(e) => setEvidenceNote(e.target.value)}
              placeholder="Contoh: Arsip dasarian terkirim via Srikandi, email, dan SIH3..."
            />
          </div>

          {/* Kendala Box */}
          {status === 'KENDALA' && (
            <div className="logbook-kendala-box">
              <label className="logbook-field-label">Kategori Kendala</label>
              <div className="logbook-kendala-chips">
                {kendalaCategories.map((cat) => (
                  <button
                    key={cat}
                    type="button"
                    className={`logbook-kendala-chip ${kendalaCategory === cat ? 'active' : ''}`}
                    onClick={() => setKendalaCategory(cat)}
                  >
                    {cat}
                  </button>
                ))}
              </div>
              <textarea
                rows={2}
                className="logbook-textarea"
                value={kendalaNote}
                onChange={(e) => setKendalaNote(e.target.value)}
                placeholder="Uraian kendala operasional..."
              />
              <label className="logbook-checkbox-row">
                <input
                  type="checkbox"
                  checked={excludeFromKpi}
                  onChange={(e) => setExcludeFromKpi(e.target.checked)}
                />
                <span>Ajukan Force Majeure (kecualikan dari pembagi KPI saat diparaf)</span>
              </label>
            </div>
          )}
        </div>

        <div className="logbook-modal-footer">
          <div className="logbook-kpi-muted text-xs tabular-nums">
            {selectedActivityIds.length} kegiatan dipilih
          </div>
          <div className="logbook-modal-footer-right">
            <button type="button" className="ds-btn-secondary" onClick={onClose} disabled={submitting}>
              Batal
            </button>
            <button
              type="submit"
              className="ds-btn-primary"
              disabled={submitting || selectedActivityIds.length === 0}
            >
              <CheckCircle2 size={14} />
              <span>
                {submitting
                  ? 'Menyimpan...'
                  : `Simpan ${selectedActivityIds.length} Kegiatan Sekaligus`}
              </span>
            </button>
          </div>
        </div>
      </form>
    </div>
  );
}
