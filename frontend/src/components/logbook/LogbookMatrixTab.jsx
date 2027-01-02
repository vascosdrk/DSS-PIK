import React, { useState, useMemo, useEffect } from 'react';
import {
  ChevronLeft,
  ChevronRight,
  Search,
  Award,
  CheckCheck,
  Check,
  Plus,
  AlertOctagon,
  Sparkles,
  Layers,
  X,
} from 'lucide-react';
import { API_ENDPOINTS, authFetch } from '../../config';
import { buildDescendingYears } from '../../utils/wibTime';
import LogbookEntryModal from './LogbookEntryModal';
import LogbookBulkFillModal from './LogbookBulkFillModal';

const CATEGORY_OPTIONS = [
  { id: 'ALL', label: 'Semua' },
  { id: 'HARIAN', label: 'Harian' },
  { id: 'DASARIAN', label: 'Dasarian' },
  { id: 'BULANAN', label: 'Bulanan' },
  { id: 'MUSIMAN', label: 'Musiman' },
];

const CATEGORY_TITLES = {
  HARIAN: 'Kegiatan Harian',
  DASARIAN: 'Kegiatan Dasarian',
  BULANAN: 'Kegiatan Bulanan',
  MUSIMAN: 'Kegiatan Musiman',
};

const YEAR_OPTIONS = buildDescendingYears({ minYear: 2025, futurePadding: 2 }).reverse();

const FALLBACK_INITIALS_MAP = {
  Atikah: 'AT',
  Ade: 'AD',
  Vasco: 'VS',
  Yazid: 'YZ',
  Fauzan: 'FZ',
  Wulung: 'WL',
  Sandi: 'SN',
};

function formatCompactInitials(entry, personnelList) {
  let parts = [];
  if (entry?.personnel_initials_cache) {
    parts = entry.personnel_initials_cache
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);
  } else if (Array.isArray(entry?.personnel_ids) && entry.personnel_ids.length > 0 && personnelList?.length) {
    const byId = new Map(personnelList.map((p) => [p.id, p.initials || FALLBACK_INITIALS_MAP[p.short_name] || p.short_name.slice(0, 2).toUpperCase()]));
    parts = entry.personnel_ids.map((id) => byId.get(id)).filter(Boolean);
  } else if (entry?.personnel_names) {
    parts = entry.personnel_names
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean)
      .map((n) => FALLBACK_INITIALS_MAP[n] || n.slice(0, 2).toUpperCase());
  }
  if (!parts.length) return '—';
  if (parts.length <= 2) return parts.join(', ');
  return `${parts[0]}, ${parts[1]} +${parts.length - 2}`;
}

function getScoreTone(entry) {
  if (!entry) return '';
  if (entry.status === 'KENDALA') return 'cell-kendala';
  if (entry.score_pct === null || entry.score_pct === undefined) return 'cell-neutral';
  if (entry.score_pct >= 100) return 'cell-score-full';
  if (entry.score_pct > 0) return 'cell-score-partial';
  return 'cell-score-zero';
}

export default function LogbookMatrixTab({
  year,
  month,
  monthNames,
  onChangeYear,
  onChangeMonth,
  onPrevMonth,
  onNextMonth,
  category,
  onChangeCategory,
  kpiOnly,
  onToggleKpiOnly,
  matrixData,
  metaData,
  loading,
  suggestions = [],
  jumpTarget = null,
  onClearJumpTarget,
  onDataChanged,
  currentUser,
}) {
  const [searchQuery, setSearchQuery] = useState('');
  const [modalTarget, setModalTarget] = useState(null); // { activity, dateStr, entry }
  const [bulkModalDate, setBulkModalDate] = useState(null); // null | 'YYYY-MM-DD'
  const [batchModalOpen, setBatchModalOpen] = useState(false);
  const [batchVerifierId, setBatchVerifierId] = useState('');
  const [batchSubmitting, setBatchSubmitting] = useState(false);
  const [toastMsg, setToastMsg] = useState(null);

  const personnel = matrixData?.personnel || metaData?.personnel || [];
  const days = matrixData?.days || [];
  const activities = matrixData?.activities || [];
  const entries = matrixData?.entries || [];

  const defaultKetuaId = useMemo(() => {
    const ketua = personnel.find((p) => p.role === 'ketua_tim');
    return ketua ? String(ketua.id) : personnel[0] ? String(personnel[0].id) : '';
  }, [personnel]);

  // Index entries by `${activity_id}::${entry_date}`
  const entryLookup = useMemo(() => {
    const map = {};
    entries.forEach((e) => {
      map[`${e.activity_id}::${e.entry_date}`] = e;
    });
    return map;
  }, [entries]);

  const filteredActivities = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return activities;
    return activities.filter(
      (a) =>
        (a.description || '').toLowerCase().includes(q) ||
        (a.code || '').toLowerCase().includes(q) ||
        (a.deadline_label || '').toLowerCase().includes(q)
    );
  }, [activities, searchQuery]);

  // Group rows by category when viewing ALL
  const groupedRows = useMemo(() => {
    if (category !== 'ALL') {
      return [{ cat: category, items: filteredActivities }];
    }
    const order = ['HARIAN', 'DASARIAN', 'BULANAN', 'MUSIMAN'];
    const map = { HARIAN: [], DASARIAN: [], BULANAN: [], MUSIMAN: [] };
    filteredActivities.forEach((a) => {
      if (map[a.category]) map[a.category].push(a);
    });
    return order
      .filter((c) => map[c].length > 0)
      .map((c) => ({ cat: c, items: map[c] }));
  }, [filteredActivities, category]);

  const pendingEntries = useMemo(
    () => entries.filter((e) => e.paraf_status !== 'APPROVED'),
    [entries]
  );

  const showToast = (msg) => {
    setToastMsg(msg);
    setTimeout(() => setToastMsg(null), 3200);
  };

  const handleOpenCell = (activity, dateStr) => {
    const existing = entryLookup[`${activity.id}::${dateStr}`] || null;
    setModalTarget({ activity, dateStr, entry: existing });
  };

  useEffect(() => {
    if (!jumpTarget || !activities.length) return;
    const act = activities.find((a) => a.id === jumpTarget.activityId);
    if (act) {
      const existing = entryLookup[`${act.id}::${jumpTarget.entryDate}`] || null;
      setModalTarget({ activity: act, dateStr: jumpTarget.entryDate, entry: existing });
      if (onClearJumpTarget) onClearJumpTarget();
    }
  }, [jumpTarget, activities, entryLookup, onClearJumpTarget]);

  const handleQuickLogSuggestion = async (sug) => {
    const act = (metaData?.activities || activities).find((a) => a.id === sug.activity_id);
    if (act) {
      setModalTarget({
        activity: act,
        dateStr: sug.entry_date,
        entry: {
          activity_id: sug.activity_id,
          entry_date: sug.entry_date,
          status: 'SELESAI',
          personnel_ids: sug.prefill_payload?.personnel_ids || [],
          evidence_note: sug.prefill_payload?.evidence_note || '',
          _isPrefillDraft: true,
        },
      });
    }
  };

  const handleOpenBatchModal = () => {
    setBatchVerifierId(defaultKetuaId);
    setBatchModalOpen(true);
  };

  const handleConfirmBatchParaf = async () => {
    if (!pendingEntries.length) return;
    setBatchSubmitting(true);
    try {
      const res = await authFetch(API_ENDPOINTS.LOGBOOK_ENTRIES_PARAF_BATCH, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          entry_ids: pendingEntries.map((e) => e.id),
          paraf_status: 'APPROVED',
          paraf_by_id: batchVerifierId ? Number(batchVerifierId) : null,
        }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `HTTP ${res.status}`);
      }
      const data = await res.json();
      setBatchModalOpen(false);
      showToast(`${data.updated_count} entri berhasil diparaf oleh ${data.paraf_by_name || 'Verifikator'}.`);
      if (onDataChanged) onDataChanged();
    } catch (err) {
      showToast(`Gagal memproses paraf massal: ${err.message}`);
    } finally {
      setBatchSubmitting(false);
    }
  };

  return (
    <div className="logbook-matrix-section">
      {/* Toolbar */}
      <section className="ds-card logbook-toolbar-card">
        <div className="logbook-toolbar-row">
          {/* Category Segmented Control */}
          <div className="ds-segmented" role="tablist" aria-label="Filter Kategori Kegiatan">
            {CATEGORY_OPTIONS.map((opt) => (
              <button
                key={opt.id}
                type="button"
                role="tab"
                aria-selected={category === opt.id}
                className={`ds-segmented-btn ${category === opt.id ? 'active' : ''}`}
                onClick={() => onChangeCategory(opt.id)}
              >
                {opt.label}
              </button>
            ))}
          </div>

          {/* Period Selector */}
          <div className="logbook-period-controls">
            <button
              type="button"
              className="ds-btn-secondary logbook-icon-btn"
              onClick={onPrevMonth}
              title="Bulan sebelumnya"
              aria-label="Bulan sebelumnya"
            >
              <ChevronLeft size={15} />
            </button>
            <select
              className="logbook-select"
              value={month}
              onChange={(e) => onChangeMonth(Number(e.target.value))}
              aria-label="Pilih Bulan"
            >
              {monthNames.map((label, idx) => (
                <option key={label} value={idx + 1}>
                  {label}
                </option>
              ))}
            </select>
            <select
              className="logbook-select logbook-select-year tabular-nums"
              value={year}
              onChange={(e) => onChangeYear(Number(e.target.value))}
              aria-label="Pilih Tahun"
            >
              {YEAR_OPTIONS.map((y) => (
                <option key={y} value={y}>
                  {y}
                </option>
              ))}
            </select>
            <button
              type="button"
              className="ds-btn-secondary logbook-icon-btn"
              onClick={onNextMonth}
              title="Bulan berikutnya"
              aria-label="Bulan berikutnya"
            >
              <ChevronRight size={15} />
            </button>
          </div>
        </div>

        <div className="logbook-toolbar-row logbook-toolbar-row-secondary">
          <div className="logbook-search-box">
            <Search size={14} className="logbook-search-icon" />
            <input
              type="text"
              className="logbook-search-input"
              placeholder="Cari uraian kegiatan, kode, atau batas waktu..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
            />
            {searchQuery && (
              <button
                type="button"
                className="logbook-search-clear"
                onClick={() => setSearchQuery('')}
                aria-label="Hapus pencarian"
              >
                <X size={13} />
              </button>
            )}
          </div>

          <div className="logbook-toolbar-actions">
            <button
              type="button"
              className={`logbook-toggle-pill ${kpiOnly ? 'active' : ''}`}
              onClick={onToggleKpiOnly}
              aria-pressed={kpiOnly}
            >
              <Award size={14} />
              <span>KPI Tim Saja</span>
            </button>

            <button
              type="button"
              className="ds-btn-secondary logbook-batch-paraf-btn"
              disabled={pendingEntries.length === 0}
              onClick={handleOpenBatchModal}
              title={
                pendingEntries.length > 0
                  ? `Setujui ${pendingEntries.length} entri menunggu paraf`
                  : 'Tidak ada entri menunggu paraf pada tampilan ini'
              }
            >
              <CheckCheck size={15} />
              <span>
                Paraf Semua Pending
                {pendingEntries.length > 0 ? ` (${pendingEntries.length})` : ''}
              </span>
            </button>

            <button
              type="button"
              className="ds-btn-primary"
              onClick={() =>
                setBulkModalDate(
                  matrixData?.today_wib && matrixData.today_wib.startsWith(`${year}-${String(month).padStart(2, '0')}`)
                    ? matrixData.today_wib
                    : `${year}-${String(month).padStart(2, '0')}-01`
                )
              }
              title="Isi beberapa kegiatan sekaligus berdasarkan tanggal atau batas waktu"
            >
              <Layers size={15} />
              <span>Isi Sekaligus</span>
            </button>
          </div>
        </div>
      </section>

      {toastMsg && (
        <div className="logbook-toast" role="status">
          <Check size={15} />
          <span>{toastMsg}</span>
        </div>
      )}

      {/* Non-intrusive Read-Only DSS-PIK Activity Suggestions Bar */}
      {suggestions.length > 0 && (
        <section className="ds-card logbook-suggestions-bar" aria-label="Saran dari DSS-PIK">
          <div className="logbook-suggestions-head">
            <Sparkles size={14} className="logbook-title-icon" />
            <span>Saran dari DSS-PIK hari ini:</span>
          </div>
          <div className="logbook-suggestions-pills">
            {suggestions.map((sug) => (
              <button
                key={`${sug.activity_code}-${sug.entry_date}`}
                type="button"
                className="logbook-suggestion-pill"
                onClick={() => handleQuickLogSuggestion(sug)}
                title={sug.reason}
              >
                <Plus size={12} />
                <span>
                  {sug.activity_code} · {sug.description.slice(0, 44)}
                  {sug.description.length > 44 ? '…' : ''}
                </span>
              </button>
            ))}
          </div>
        </section>
      )}

      {/* Matrix Table */}
      <section className="ds-card logbook-table-card">
        <div className="logbook-table-scroll">
          <table className="logbook-matrix-table">
            <thead>
              <tr>
                <th className="logbook-sticky-col logbook-col-desc" rowSpan={2}>
                  Deskripsi Kegiatan
                </th>
                <th className="logbook-col-dl" rowSpan={2}>
                  Deadline
                </th>
                <th className="logbook-col-pen" rowSpan={2}>
                  Pengurangan
                </th>
                {days.map((d) => (
                  <th
                    key={d.date}
                    className={`logbook-col-day tabular-nums ${d.is_weekend ? 'is-weekend' : ''} ${
                      d.is_today ? 'is-today' : ''
                    }`}
                  >
                    <button
                      type="button"
                      className="logbook-day-hdr-btn"
                      onClick={() => setBulkModalDate(d.date)}
                      title={`Klik untuk isi sekaligus tanggal ${d.date}`}
                    >
                      <span>{d.day}</span>
                      {d.is_today && <span className="logbook-today-dot" title="Hari ini (WIB)" />}
                    </button>
                  </th>
                ))}
              </tr>
              <tr className="logbook-fod-row">
                {days.map((d) => {
                  const fodItems = d.on_duty || [];
                  const fodShort =
                    fodItems.length > 0
                      ? fodItems
                          .map((p) => p.initials || FALLBACK_INITIALS_MAP[p.short_name] || p.short_name.slice(0, 2).toUpperCase())
                          .join('/')
                      : '—';
                  const fodTooltip =
                    fodItems.length > 0
                      ? `On-Duty (${d.date}): ${fodItems
                          .map((p) => `${p.short_name} (${p.shift_code})`)
                          .join(', ')}`
                      : `Belum ada piket R/AK (${d.date})`;
                  return (
                    <th
                      key={`fod-${d.date}`}
                      className={`logbook-col-fod ${d.is_weekend ? 'is-weekend' : ''} ${
                        d.is_today ? 'is-today' : ''
                      }`}
                      title={fodTooltip}
                    >
                      {fodShort}
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {loading && activities.length === 0 ? (
                <tr>
                  <td colSpan={3 + Math.max(days.length, 1)} className="logbook-empty-state">
                    Memuat matriks logbook...
                  </td>
                </tr>
              ) : filteredActivities.length === 0 ? (
                <tr>
                  <td colSpan={3 + Math.max(days.length, 1)} className="logbook-empty-state">
                    Tidak ada kegiatan yang sesuai filter pencarian.
                  </td>
                </tr>
              ) : (
                groupedRows.map((group) => (
                  <React.Fragment key={group.cat}>
                    {category === 'ALL' && (
                      <tr className="logbook-category-divider">
                        <td className="logbook-sticky-col logbook-category-label">
                          {CATEGORY_TITLES[group.cat] || group.cat}
                          <span className="logbook-cat-count tabular-nums">{group.items.length}</span>
                        </td>
                        <td colSpan={2 + days.length} className="logbook-category-spacer" />
                      </tr>
                    )}
                    {group.items.map((act) => {
                      const isSub = Boolean(act.parent_code);
                      return (
                        <tr key={act.id} className={isSub ? 'logbook-row-sub' : 'logbook-row-main'}>
                          <td className="logbook-sticky-col logbook-cell-desc">
                            <div className={`logbook-desc-inner ${isSub ? 'is-sub-item' : ''}`}>
                              <span className="logbook-item-no tabular-nums">{act.item_no}.</span>
                              <span className="logbook-desc-text">
                                {act.description}
                                {act.is_kpi_utama && (
                                  <span className="logbook-kpi-badge" title="Indikator Kinerja Utama Tim API">
                                    KPI
                                  </span>
                                )}
                              </span>
                            </div>
                          </td>
                          <td className="logbook-cell-dl">
                            <span className="logbook-dl-pill">{act.deadline_label}</span>
                          </td>
                          <td className="logbook-cell-pen" title={act.penalty_label}>
                            <span className="logbook-pen-text">{act.penalty_label}</span>
                          </td>
                          {days.map((d) => {
                            const entry = entryLookup[`${act.id}::${d.date}`];
                            const tone = getScoreTone(entry);
                            const cellTitle = entry
                              ? entry.status === 'KENDALA'
                                ? `Kendala: ${entry.kendala_category || 'Kendala'}${
                                    entry.exclude_from_kpi ? ' (Force Majeure)' : ''
                                  } · ${entry.paraf_status === 'APPROVED' ? 'Paraf Disetujui' : 'Menunggu Paraf'}`
                                : `Petugas: ${entry.personnel_names} · Skor: ${
                                    entry.score_pct != null ? `${entry.score_pct}%` : '—'
                                  } · ${entry.paraf_status === 'APPROVED' ? 'Paraf Disetujui' : 'Menunggu Paraf'}`
                              : `Catat ${act.code} pada ${d.date}`;

                            return (
                              <td
                                key={`${act.id}-${d.date}`}
                                className={`logbook-cell-day ${d.is_weekend ? 'is-weekend' : ''} ${
                                  d.is_today ? 'is-today' : ''
                                }`}
                              >
                                <button
                                  type="button"
                                  className={`logbook-cell-btn ${entry ? `has-entry ${tone}` : 'is-empty'}`}
                                  onClick={() => handleOpenCell(act, d.date)}
                                  title={cellTitle}
                                >
                                  {entry ? (
                                    entry.status === 'KENDALA' ? (
                                      <span className="logbook-cell-pill pill-kendala">
                                        <AlertOctagon size={10} />
                                        <span className="logbook-pill-text">
                                          {entry.kendala_category || 'Kendala'}
                                        </span>
                                        {entry.exclude_from_kpi && (
                                          <span className="logbook-fm-tag">FM</span>
                                        )}
                                        {entry.paraf_status === 'APPROVED' && (
                                          <Check size={10} className="logbook-paraf-check" />
                                        )}
                                      </span>
                                    ) : (
                                      <span className={`logbook-cell-pill ${tone}`}>
                                        <span className="logbook-pill-text">
                                          {formatCompactInitials(entry, personnel)}
                                        </span>
                                        {entry.paraf_status === 'APPROVED' && (
                                          <Check size={10} className="logbook-paraf-check" />
                                        )}
                                      </span>
                                    )
                                  ) : (
                                    <span className="logbook-cell-plus" aria-hidden="true">
                                      <Plus size={12} />
                                    </span>
                                  )}
                                </button>
                              </td>
                            );
                          })}
                        </tr>
                      );
                    })}
                  </React.Fragment>
                ))
              )}
            </tbody>
          </table>
        </div>

        {/* Compact Single-Line Personnel Initials Legend (Opsi B) */}
        {personnel.length > 0 && (
          <div className="logbook-initials-legend" aria-label="Legenda Inisial Personel">
            <span className="logbook-legend-title">Inisial:</span>
            {personnel.map((p, idx) => (
              <React.Fragment key={p.id}>
                <span>
                  <strong>{p.initials || FALLBACK_INITIALS_MAP[p.short_name] || p.short_name.slice(0, 2).toUpperCase()}</strong>:{' '}
                  {p.short_name}
                </span>
                {idx < personnel.length - 1 && <span className="logbook-legend-sep">&middot;</span>}
              </React.Fragment>
            ))}
          </div>
        )}
      </section>

      {/* Bulk Fill Modal (by Date / Deadline) */}
      {bulkModalDate && (
        <LogbookBulkFillModal
          isOpen={Boolean(bulkModalDate)}
          onClose={() => setBulkModalDate(null)}
          initialDate={bulkModalDate}
          activities={metaData?.activities || activities}
          personnel={personnel}
          entryLookup={entryLookup}
          onDutyByDate={matrixData?.on_duty_by_date || {}}
          shiftsByDate={matrixData?.shifts_by_date || {}}
          onDutyMonthIds={matrixData?.on_duty_month_personnel_ids || []}
          kendalaCategories={
            metaData?.kendala_categories || [
              'AWOS OFF',
              'Web Error',
              'Proses Perencanaan',
              'Jaringan/Server',
              'Lainnya',
            ]
          }
          onSaved={(msg) => {
            setBulkModalDate(null);
            if (msg) showToast(msg);
            if (onDataChanged) onDataChanged();
          }}
        />
      )}

      {/* Click-to-Fill Entry Modal */}
      {modalTarget && (
        <LogbookEntryModal
          isOpen={Boolean(modalTarget)}
          onClose={() => setModalTarget(null)}
          activity={modalTarget.activity}
          entryDate={modalTarget.dateStr}
          existingEntry={modalTarget.entry}
          personnel={personnel}
          onDutyOnDate={matrixData?.on_duty_by_date?.[modalTarget.dateStr] || []}
          shiftsOnDate={matrixData?.shifts_by_date?.[modalTarget.dateStr] || {}}
          onDutyMonthIds={matrixData?.on_duty_month_personnel_ids || []}
          kendalaCategories={
            metaData?.kendala_categories || [
              'AWOS OFF',
              'Web Error',
              'Proses Perencanaan',
              'Jaringan/Server',
              'Lainnya',
            ]
          }
          onSaved={(msg) => {
            setModalTarget(null);
            if (msg) showToast(msg);
            if (onDataChanged) onDataChanged();
          }}
          currentUser={currentUser}
        />
      )}

      {/* Batch Paraf Confirmation Modal */}
      {batchModalOpen && (
        <div
          className="logbook-modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label="Konfirmasi Paraf Massal"
          onClick={(e) => {
            if (e.target === e.currentTarget && !batchSubmitting) setBatchModalOpen(false);
          }}
        >
          <div className="logbook-modal-shell logbook-modal-sm">
            <div className="logbook-modal-header">
              <div>
                <h3 className="logbook-modal-title">Paraf Semua Entri Menunggu</h3>
                <p className="logbook-modal-subtitle">
                  Menyetujui {pendingEntries.length} entri logbook pada tampilan bulan ini sekaligus.
                </p>
              </div>
              <button
                type="button"
                className="logbook-modal-close"
                onClick={() => setBatchModalOpen(false)}
                aria-label="Tutup dialog"
              >
                <X size={16} />
              </button>
            </div>
            <div className="logbook-modal-body">
              <label className="logbook-field-label" htmlFor="batch-verifier-select">
                Verifikator / Pejabat Paraf
              </label>
              <select
                id="batch-verifier-select"
                className="logbook-input"
                value={batchVerifierId}
                onChange={(e) => setBatchVerifierId(e.target.value)}
              >
                {personnel.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.full_name} {p.role === 'ketua_tim' ? '— Ketua Tim' : ''}
                  </option>
                ))}
              </select>
            </div>
            <div className="logbook-modal-footer">
              <button
                type="button"
                className="ds-btn-secondary"
                onClick={() => setBatchModalOpen(false)}
                disabled={batchSubmitting}
              >
                Batal
              </button>
              <button
                type="button"
                className="ds-btn-primary"
                onClick={handleConfirmBatchParaf}
                disabled={batchSubmitting}
              >
                <CheckCheck size={15} />
                <span>{batchSubmitting ? 'Memproses...' : `Paraf ${pendingEntries.length} Entri`}</span>
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
