import React, { useState, useEffect, useMemo } from 'react';
import {
  X,
  CheckCircle2,
  AlertOctagon,
  AlertTriangle,
  Users,
  Sparkles,
  Trash2,
  ShieldCheck,
  RotateCcw,
  Award,
} from 'lucide-react';
import { API_ENDPOINTS, authFetch } from '../../config';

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

function previewScore(activity, entryDateStr, status, referenceDateStr, excludeFromKpi) {
  const st = (status || 'SELESAI').toUpperCase();
  const cat = (activity?.category || 'HARIAN').toUpperCase();
  const effRef = referenceDateStr || resolveDefaultRefDate(cat, entryDateStr);
  const delta = diffDaysIso(entryDateStr, effRef);
  const dayNum = cat === 'BULANAN' ? delta + 1 : Math.max(0, delta);

  if (st === 'KENDALA') {
    return {
      score: excludeFromKpi ? null : 0,
      label: excludeFromKpi ? 'Dikecualikan (FM)' : '0% (Kendala)',
      tone: excludeFromKpi ? 'tone-neutral' : 'tone-danger',
      metric: dayNum,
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
    label: `${score % 1 === 0 ? score.toFixed(0) : score.toFixed(2)}%`,
    tone: score >= 100 ? 'tone-emerald' : score > 0 ? 'tone-amber' : 'tone-danger',
    metric: dayNum,
  };
}

export default function LogbookEntryModal({
  isOpen,
  onClose,
  activity,
  entryDate,
  existingEntry,
  personnel,
  onDutyOnDate,
  shiftsOnDate,
  onDutyMonthIds,
  kendalaCategories,
  onSaved,
}) {
  const onDutyIdSet = useMemo(() => new Set((onDutyOnDate || []).map((p) => p.id)), [onDutyOnDate]);

  const defaultKetuaId = useMemo(() => {
    const k = (personnel || []).find((p) => p.role === 'ketua_tim');
    return k ? String(k.id) : personnel?.[0] ? String(personnel[0].id) : '';
  }, [personnel]);

  // Initial personnel selection for new entries based on autofill_rule
  const computeInitialPersonnelIds = () => {
    if (existingEntry) return existingEntry.personnel_ids || [];
    const rule = activity?.autofill_rule || 'ON_DUTY_DAY';
    if (rule === 'ALL_TIM_API') return (personnel || []).map((p) => p.id);
    if (rule === 'ON_DUTY_MONTH' && onDutyMonthIds && onDutyMonthIds.length > 0) {
      return [...onDutyMonthIds];
    }
    return (onDutyOnDate || []).map((p) => p.id);
  };

  const [status, setStatus] = useState(existingEntry?.status || 'SELESAI');
  const [selectedIds, setSelectedIds] = useState(computeInitialPersonnelIds);
  const [referenceDate, setReferenceDate] = useState(
    existingEntry?.reference_date || resolveDefaultRefDate(activity?.category, entryDate)
  );
  const [evidenceNote, setEvidenceNote] = useState(existingEntry?.evidence_note || '');
  const [kendalaCategory, setKendalaCategory] = useState(
    existingEntry?.kendala_category || kendalaCategories[0] || 'AWOS OFF'
  );
  const [kendalaNote, setKendalaNote] = useState(existingEntry?.kendala_note || '');
  const [excludeFromKpi, setExcludeFromKpi] = useState(Boolean(existingEntry?.exclude_from_kpi));
  const [verifierId, setVerifierId] = useState(
    existingEntry?.paraf_by_id ? String(existingEntry.paraf_by_id) : defaultKetuaId
  );

  const [submitting, setSubmitting] = useState(false);
  const [parafBusy, setParafBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState(null);

  useEffect(() => {
    const onKeyDown = (e) => {
      if (e.key === 'Escape' && !submitting) onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [onClose, submitting]);

  const togglePerson = (pid) => {
    setSelectedIds((prev) =>
      prev.includes(pid) ? prev.filter((id) => id !== pid) : [...prev, pid]
    );
  };

  // Gentle warnings when user selects someone on L / C / LN / CB / OBS
  const offDutyWarnings = useMemo(() => {
    if (status !== 'SELESAI') return [];
    const cat = (activity?.category || '').toUpperCase();
    if (cat === 'BULANAN' || cat === 'MUSIMAN') return [];
    const list = [];
    selectedIds.forEach((pid) => {
      const shift = shiftsOnDate?.[String(pid)];
      if (shift && !['R', 'AK'].includes(shift)) {
        const p = personnel.find((x) => x.id === pid);
        if (p) list.push(`${p.short_name} (${shift})`);
      }
    });
    return list;
  }, [selectedIds, shiftsOnDate, personnel, status, activity]);

  const liveScore = useMemo(
    () => previewScore(activity, entryDate, status, referenceDate, excludeFromKpi),
    [activity, entryDate, status, referenceDate, excludeFromKpi]
  );

  const handleSave = async (e) => {
    e.preventDefault();
    setErrorMsg(null);
    if (status === 'SELESAI' && selectedIds.length === 0) {
      setErrorMsg('Pilih minimal satu petugas pelaksana untuk status Selesai.');
      return;
    }
    setSubmitting(true);
    try {
      const res = await authFetch(API_ENDPOINTS.LOGBOOK_ENTRIES, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          activity_id: activity.id,
          entry_date: entryDate,
          status,
          personnel_ids: selectedIds,
          reference_date: referenceDate || null,
          exclude_from_kpi: status === 'KENDALA' ? excludeFromKpi : false,
          kendala_category: status === 'KENDALA' ? kendalaCategory : null,
          kendala_note: status === 'KENDALA' ? kendalaNote : null,
          evidence_note: evidenceNote || null,
        }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `HTTP ${res.status}`);
      }
      onSaved(`Entri ${activity.code} (${entryDate}) berhasil disimpan.`);
    } catch (err) {
      setErrorMsg(err.message);
    } finally {
      setSubmitting(false);
    }
  };

  const handleParafAction = async (nextStatus) => {
    if (!existingEntry) return;
    setParafBusy(true);
    setErrorMsg(null);
    try {
      const res = await authFetch(API_ENDPOINTS.LOGBOOK_ENTRY_PARAF(existingEntry.id), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          paraf_status: nextStatus,
          paraf_by_id: nextStatus === 'APPROVED' && verifierId ? Number(verifierId) : null,
          exclude_from_kpi: status === 'KENDALA' ? excludeFromKpi : undefined,
        }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `HTTP ${res.status}`);
      }
      onSaved(
        nextStatus === 'APPROVED'
          ? 'Entri berhasil diparaf (Disetujui).'
          : 'Paraf entri dikembalikan ke Menunggu.'
      );
    } catch (err) {
      setErrorMsg(err.message);
    } finally {
      setParafBusy(false);
    }
  };

  const handleDelete = async () => {
    if (!existingEntry) return;
    setSubmitting(true);
    setErrorMsg(null);
    try {
      const res = await authFetch(API_ENDPOINTS.LOGBOOK_ENTRY_DELETE(existingEntry.id), {
        method: 'DELETE',
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `HTTP ${res.status}`);
      }
      onSaved(`Entri ${activity.code} (${entryDate}) dihapus.`);
    } catch (err) {
      setErrorMsg(err.message);
    } finally {
      setSubmitting(false);
    }
  };

  if (!isOpen || !activity) return null;

  const isDailyOrDasarian = activity.category === 'HARIAN' || activity.category === 'DASARIAN';
  const isBulanan = activity.category === 'BULANAN';
  const isAllTeamDefault = activity.autofill_rule === 'ALL_TIM_API' || activity.category === 'MUSIMAN';

  return (
    <div
      className="logbook-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Catat Entri Logbook"
      onClick={(e) => {
        if (e.target === e.currentTarget && !submitting) onClose();
      }}
    >
      <form className="logbook-modal-shell" onSubmit={handleSave}>
        {/* Header */}
        <div className="logbook-modal-header">
          <div className="logbook-modal-head-info">
            <div className="logbook-modal-badges">
              <span className="logbook-cat-pill">{activity.category}</span>
              <span className="logbook-code-pill tabular-nums">{activity.code}</span>
              <span className="logbook-date-pill tabular-nums">{entryDate}</span>
              {activity.is_kpi_utama && (
                <span className="logbook-kpi-badge">
                  <Award size={11} /> KPI Utama
                </span>
              )}
            </div>
            <h3 className="logbook-modal-title">{activity.description}</h3>
            <div className="logbook-modal-rules">
              <span>
                Batas Waktu: <strong>{activity.deadline_label}</strong>
              </span>
              <span>·</span>
              <span>
                Aturan Skor: <strong>{activity.penalty_label}</strong>
              </span>
            </div>
          </div>
          <button
            type="button"
            className="logbook-modal-close"
            onClick={onClose}
            aria-label="Tutup modal"
          >
            <X size={16} />
          </button>
        </div>

        {/* Body */}
        <div className="logbook-modal-body">
          {errorMsg && (
            <div className="logbook-error-banner" role="alert">
              <AlertTriangle size={15} />
              <span>{errorMsg}</span>
            </div>
          )}

          {/* Mode Switch + Live Score Preview */}
          <div className="logbook-mode-score-bar">
            <div className="ds-segmented" role="radiogroup" aria-label="Status Pelaksanaan">
              <button
                type="button"
                className={`ds-segmented-btn ${status === 'SELESAI' ? 'active' : ''}`}
                onClick={() => setStatus('SELESAI')}
              >
                <CheckCircle2 size={14} />
                <span>Selesai</span>
              </button>
              <button
                type="button"
                className={`ds-segmented-btn ${status === 'KENDALA' ? 'active' : ''}`}
                onClick={() => setStatus('KENDALA')}
              >
                <AlertOctagon size={14} />
                <span>Kendala</span>
              </button>
            </div>

            <div className={`logbook-score-preview ${liveScore.tone}`}>
              <span className="logbook-score-preview-label">Pratinjau Skor</span>
              <strong className="tabular-nums">{liveScore.label}</strong>
            </div>
          </div>

          {/* Smart Personnel Picker */}
          <div className="logbook-form-group">
            <div className="logbook-group-header">
              <label className="logbook-field-label">
                <Users size={14} />
                <span>Petugas Pelaksana ({selectedIds.length} dipilih)</span>
              </label>
              <div className="logbook-prefill-actions">
                {isDailyOrDasarian && (
                  <button
                    type="button"
                    className="logbook-quick-chip"
                    onClick={() => setSelectedIds((onDutyOnDate || []).map((p) => p.id))}
                  >
                    <Sparkles size={12} />
                    <span>Pilih On-Duty Hari Ini</span>
                  </button>
                )}
                {isBulanan && !isAllTeamDefault && (
                  <button
                    type="button"
                    className="logbook-quick-chip"
                    onClick={() =>
                      setSelectedIds(
                        onDutyMonthIds?.length ? [...onDutyMonthIds] : personnel.map((p) => p.id)
                      )
                    }
                  >
                    <Sparkles size={12} />
                    <span>Pilih Semua On-Duty Bulan Ini</span>
                  </button>
                )}
                <button
                  type="button"
                  className="logbook-quick-chip"
                  onClick={() => setSelectedIds(personnel.map((p) => p.id))}
                >
                  <span>Pilih Semua Tim API</span>
                </button>
              </div>
            </div>

            <div className="logbook-personnel-grid">
              {personnel.map((p) => {
                const isSelected = selectedIds.includes(p.id);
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
                    <span className="logbook-person-name">{p.short_name}</span>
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

            {offDutyWarnings.length > 0 && (
              <div className="logbook-soft-warning">
                <AlertTriangle size={14} />
                <span>
                  Catatan jadwal: <strong>{offDutyWarnings.join(', ')}</strong> tidak berstatus
                  piket R/AK pada tanggal {entryDate}. Pastikan penugasan sudah sesuai.
                </span>
              </div>
            )}
          </div>

          {/* Reference Date (H0) & Evidence */}
          <div className="logbook-two-col">
            <div className="logbook-form-group">
              <label className="logbook-field-label" htmlFor="logbook-ref-date">
                Tanggal Acuan (H0)
              </label>
              <input
                id="logbook-ref-date"
                type="date"
                className="logbook-input tabular-nums"
                value={referenceDate}
                onChange={(e) => setReferenceDate(e.target.value)}
              />
              <span className="logbook-field-hint">
                Otomatis mengikuti jadwal {activity.category.toLowerCase()}; ubah jika mencatat
                penyelesaian susulan atau tanggal acuan pusat.
              </span>
            </div>

            <div className="logbook-form-group">
              <label className="logbook-field-label" htmlFor="logbook-evidence">
                Bukti Dukung / Tautan (Opsional)
              </label>
              <input
                id="logbook-evidence"
                type="text"
                className="logbook-input"
                placeholder={activity.evidence_hint || 'Tautan arsip, nomor surat, atau catatan bukti...'}
                value={evidenceNote}
                onChange={(e) => setEvidenceNote(e.target.value)}
              />
              {activity.skp_target_label && (
                <span className="logbook-field-hint">Target SKP: {activity.skp_target_label}</span>
              )}
            </div>
          </div>

          {/* Kendala Section */}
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

              <label className="logbook-field-label" htmlFor="logbook-kendala-note">
                Uraian Kendala Operasional
              </label>
              <textarea
                id="logbook-kendala-note"
                rows={2}
                className="logbook-textarea"
                placeholder="Jelaskan kendala teknis/operasional yang terjadi..."
                value={kendalaNote}
                onChange={(e) => setKendalaNote(e.target.value)}
              />

              <label className="logbook-checkbox-row">
                <input
                  type="checkbox"
                  checked={excludeFromKpi}
                  onChange={(e) => setExcludeFromKpi(e.target.checked)}
                />
                <span>
                  Ajukan Force Majeure (kecualikan dari pembagi skor KPI saat diparaf verifikator)
                </span>
              </label>
            </div>
          )}

          {/* Built-in Verification / Paraf Bar (for already-saved entries) */}
          {existingEntry && existingEntry.id && (
            <div className="logbook-paraf-bar">
              <div className="logbook-paraf-head">
                <div className="logbook-paraf-status-line">
                  <ShieldCheck size={16} />
                  <strong>Verifikasi &amp; Paraf</strong>
                  <span
                    className={`logbook-paraf-pill ${
                      existingEntry.paraf_status === 'APPROVED' ? 'approved' : 'pending'
                    }`}
                  >
                    {existingEntry.paraf_status === 'APPROVED' ? 'Disetujui' : 'Menunggu Paraf'}
                  </span>
                </div>
                {existingEntry.paraf_status === 'APPROVED' && existingEntry.paraf_by_name && (
                  <span className="logbook-paraf-meta tabular-nums">
                    Oleh {existingEntry.paraf_by_name}
                    {existingEntry.paraf_at ? ` · ${existingEntry.paraf_at.replace('T', ' ').slice(0, 16)} WIB` : ''}
                  </span>
                )}
              </div>

              <div className="logbook-paraf-controls">
                <select
                  className="logbook-input logbook-paraf-select"
                  value={verifierId}
                  onChange={(e) => setVerifierId(e.target.value)}
                  aria-label="Pilih Verifikator Paraf"
                >
                  {personnel.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.full_name} {p.role === 'ketua_tim' ? '— Ketua Tim' : ''}
                    </option>
                  ))}
                </select>

                {existingEntry.paraf_status === 'APPROVED' ? (
                  <button
                    type="button"
                    className="ds-btn-secondary"
                    onClick={() => handleParafAction('PENDING')}
                    disabled={parafBusy}
                  >
                    <RotateCcw size={14} />
                    <span>Batalkan Paraf</span>
                  </button>
                ) : (
                  <button
                    type="button"
                    className="ds-btn-secondary logbook-paraf-approve-btn"
                    onClick={() => handleParafAction('APPROVED')}
                    disabled={parafBusy}
                  >
                    <CheckCircle2 size={14} />
                    <span>{parafBusy ? 'Memproses...' : 'Paraf Setujui'}</span>
                  </button>
                )}
              </div>
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="logbook-modal-footer">
          <div className="logbook-modal-footer-left">
            {existingEntry && existingEntry.id && (
              <button
                type="button"
                className="logbook-btn-danger"
                onClick={handleDelete}
                disabled={submitting}
              >
                <Trash2 size={14} />
                <span>Hapus Entri</span>
              </button>
            )}
          </div>
          <div className="logbook-modal-footer-right">
            <button
              type="button"
              className="ds-btn-secondary"
              onClick={onClose}
              disabled={submitting}
            >
              Batal
            </button>
            <button type="submit" className="ds-btn-primary" disabled={submitting}>
              <CheckCircle2 size={15} />
              <span>{submitting ? 'Menyimpan...' : 'Simpan Entri'}</span>
            </button>
          </div>
        </div>
      </form>
    </div>
  );
}
