import React, { useState, useEffect, useRef } from 'react';
import {
  ChevronLeft,
  ChevronRight,
  Wand2,
  Clock,
  Check,
  Info,
} from 'lucide-react';
import { API_ENDPOINTS, authFetch } from '../../config';
import { buildDescendingYears } from '../../utils/wibTime';

const SHIFT_ORDER = ['R', 'AK', 'OBS', 'L', 'C', 'LN', 'CB'];
const YEAR_OPTIONS = buildDescendingYears({ minYear: 2025, futurePadding: 2 }).reverse();

export default function DutyScheduleTab({
  year,
  month,
  monthNames,
  onChangeYear,
  onChangeMonth,
  onPrevMonth,
  onNextMonth,
  scheduleData,
  loading,
  onScheduleChanged,
}) {
  const [editingCell, setEditingCell] = useState(null); // { personnelId, dateStr, shortName }
  const [savingCellKey, setSavingCellKey] = useState(null);
  const [toastMsg, setToastMsg] = useState(null);

  // Quick-fill pattern state
  const [patternPersonId, setPatternPersonId] = useState('');
  const [patternMode, setPatternMode] = useState('CYCLE_4AK_2L');
  const [patternOffset, setPatternOffset] = useState(0);
  const [patternApplying, setPatternApplying] = useState(false);

  const popoverRef = useRef(null);
  const rows = scheduleData?.rows || [];
  const days = scheduleData?.days || [];
  const shiftDict = scheduleData?.shift_codes || {};

  useEffect(() => {
    if (!patternPersonId && rows.length > 0) {
      setPatternPersonId(String(rows[0].id));
    }
  }, [rows, patternPersonId]);

  useEffect(() => {
    const handleOutsideClick = (e) => {
      if (popoverRef.current && !popoverRef.current.contains(e.target)) {
        setEditingCell(null);
      }
    };
    const handleEsc = (e) => {
      if (e.key === 'Escape') setEditingCell(null);
    };
    document.addEventListener('mousedown', handleOutsideClick);
    window.addEventListener('keydown', handleEsc);
    return () => {
      document.removeEventListener('mousedown', handleOutsideClick);
      window.removeEventListener('keydown', handleEsc);
    };
  }, []);

  const showToast = (msg) => {
    setToastMsg(msg);
    setTimeout(() => setToastMsg(null), 3000);
  };

  const handleSelectShift = async (personnelId, dateStr, shiftCode) => {
    const key = `${personnelId}::${dateStr}`;
    setSavingCellKey(key);
    setEditingCell(null);
    try {
      const res = await authFetch(API_ENDPOINTS.LOGBOOK_SCHEDULE_CELL, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          personnel_id: personnelId,
          duty_date: dateStr,
          shift_code: shiftCode,
        }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `HTTP ${res.status}`);
      }
      if (onScheduleChanged) onScheduleChanged();
    } catch (err) {
      showToast(`Gagal mengubah jadwal: ${err.message}`);
    } finally {
      setSavingCellKey(null);
    }
  };

  const handleApplyPattern = async () => {
    if (!patternPersonId) return;
    setPatternApplying(true);
    try {
      const patternPayload = {
        personnel_id: Number(patternPersonId),
        year,
        month,
        mode: patternMode === 'ALL_OBS' ? 'FILL_ALL' : patternMode,
        shift_code: patternMode === 'ALL_OBS' ? 'OBS' : undefined,
        cycle_offset: Number(patternOffset) || 0,
      };
      const res = await authFetch(API_ENDPOINTS.LOGBOOK_SCHEDULE_BULK, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pattern: patternPayload }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `HTTP ${res.status}`);
      }
      const data = await res.json();
      const targetPerson = rows.find((r) => String(r.id) === String(patternPersonId));
      showToast(
        `Pola jadwal diterapkan untuk ${targetPerson?.short_name || 'personel'} (${data.updated_count} hari).`
      );
      if (onScheduleChanged) onScheduleChanged();
    } catch (err) {
      showToast(`Gagal menerapkan pola jadwal: ${err.message}`);
    } finally {
      setPatternApplying(false);
    }
  };

  return (
    <div className="logbook-schedule-section">
      {/* Toolbar: Period + Bulk Quick-Fill Helper */}
      <section className="ds-card logbook-toolbar-card">
        <div className="logbook-toolbar-row">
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
              aria-label="Pilih Bulan Jadwal"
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
              aria-label="Pilih Tahun Jadwal"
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

          <div className="logbook-bulk-helper">
            <span className="logbook-bulk-label">Isi Cepat Pola:</span>
            <select
              className="logbook-select"
              value={patternPersonId}
              onChange={(e) => setPatternPersonId(e.target.value)}
              aria-label="Pilih Personel"
            >
              {rows.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.short_name}
                </option>
              ))}
            </select>
            <select
              className="logbook-select"
              value={patternMode}
              onChange={(e) => setPatternMode(e.target.value)}
              aria-label="Pilih Pola Dinas"
            >
              <option value="CYCLE_4AK_2L">Siklus 4 AK / 2 L</option>
              <option value="WEEKDAYS_R">Reguler Senin–Jumat (R)</option>
              <option value="ALL_OBS">Semua Hari OBS</option>
            </select>
            {patternMode === 'CYCLE_4AK_2L' && (
              <select
                className="logbook-select"
                value={patternOffset}
                onChange={(e) => setPatternOffset(Number(e.target.value))}
                aria-label="Offset Mulai Siklus"
                title="Posisi awal tanggal 1 pada siklus 6 hari (4 AK + 2 L)"
              >
                <option value={0}>Tgl 1: AK (hari 1)</option>
                <option value={1}>Tgl 1: AK (hari 2)</option>
                <option value={2}>Tgl 1: AK (hari 3)</option>
                <option value={3}>Tgl 1: AK (hari 4)</option>
                <option value={4}>Tgl 1: Libur (hari 1)</option>
                <option value={5}>Tgl 1: Libur (hari 2)</option>
              </select>
            )}
            <button
              type="button"
              className="ds-btn-primary"
              onClick={handleApplyPattern}
              disabled={patternApplying || !patternPersonId}
            >
              <Wand2 size={14} />
              <span>{patternApplying ? 'Menerapkan...' : 'Terapkan Pola'}</span>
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

      {/* Monthly Duty Grid */}
      <section className="ds-card logbook-table-card">
        <div className="logbook-card-header-bar">
          <div>
            <h3 className="logbook-card-title">
              Kalender Jadwal Dinas Tim API — {monthNames[month - 1]} {year}
            </h3>
            <p className="logbook-card-hint">
              Klik sel tanggal untuk mengganti kode dinas (R, AK, OBS, L, C, LN, CB).
            </p>
          </div>
        </div>

        <div className="logbook-table-scroll">
          <table className="logbook-schedule-table">
            <thead>
              <tr>
                <th className="logbook-sticky-col logbook-col-person">Personel Tim API</th>
                {days.map((d) => (
                  <th
                    key={d.date}
                    className={`logbook-col-day tabular-nums ${d.is_weekend ? 'is-weekend' : ''} ${
                      d.is_today ? 'is-today' : ''
                    }`}
                  >
                    <div className="logbook-day-num-wrap">
                      <span>{d.day}</span>
                      {d.is_today && <span className="logbook-today-dot" />}
                    </div>
                  </th>
                ))}
                <th className="logbook-col-stat">R/AK</th>
                <th className="logbook-col-stat">Jam</th>
              </tr>
            </thead>
            <tbody>
              {loading && rows.length === 0 ? (
                <tr>
                  <td colSpan={3 + Math.max(days.length, 1)} className="logbook-empty-state">
                    Memuat jadwal dinas...
                  </td>
                </tr>
              ) : (
                rows.map((person) => (
                  <tr key={person.id}>
                    <td className="logbook-sticky-col logbook-cell-person">
                      <div className="logbook-person-cell-inner">
                        <strong>{person.short_name}</strong>
                        <span className="logbook-person-fullname">{person.full_name}</span>
                      </div>
                    </td>
                    {days.map((d) => {
                      const code = person.shifts?.[d.date] || '';
                      const cellKey = `${person.id}::${d.date}`;
                      const isEditing =
                        editingCell &&
                        editingCell.personnelId === person.id &&
                        editingCell.dateStr === d.date;
                      const isSaving = savingCellKey === cellKey;
                      return (
                        <td
                          key={cellKey}
                          className={`logbook-sched-cell ${d.is_weekend ? 'is-weekend' : ''} ${
                            d.is_today ? 'is-today' : ''
                          }`}
                        >
                          <div className="logbook-sched-cell-wrap">
                            <button
                              type="button"
                              className={`logbook-shift-badge ${
                                code ? `shift-${code.toLowerCase()}` : 'shift-empty'
                              } ${isSaving ? 'is-saving' : ''}`}
                              onClick={() =>
                                setEditingCell(
                                  isEditing
                                    ? null
                                    : { personnelId: person.id, dateStr: d.date, shortName: person.short_name }
                                )
                              }
                              title={`${person.short_name} · ${d.date}: ${
                                code ? `${code} (${shiftDict[code]?.label || code})` : 'Belum diatur'
                              }`}
                            >
                              {code || '·'}
                            </button>

                            {isEditing && (
                              <div className="logbook-shift-popover" ref={popoverRef} role="menu">
                                <div className="logbook-shift-popover-title tabular-nums">
                                  {person.short_name} · Tgl {d.day}
                                </div>
                                <div className="logbook-shift-popover-grid">
                                  {SHIFT_ORDER.map((sc) => (
                                    <button
                                      key={sc}
                                      type="button"
                                      role="menuitem"
                                      className={`logbook-shift-opt shift-${sc.toLowerCase()} ${
                                        code === sc ? 'is-current' : ''
                                      }`}
                                      onClick={() => handleSelectShift(person.id, d.date, sc)}
                                    >
                                      {sc}
                                    </button>
                                  ))}
                                </div>
                              </div>
                            )}
                          </div>
                        </td>
                      );
                    })}
                    <td className="logbook-cell-stat tabular-nums">{person.summary.klimat_days}</td>
                    <td className="logbook-cell-stat tabular-nums">
                      {person.summary.total_work_hours.toFixed(0)}j
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        {/* Official BMKG Shift Legend Bar */}
        <div className="logbook-legend-bar">
          <span className="logbook-legend-head">
            <Info size={14} /> Keterangan Kode Dinas:
          </span>
          <div className="logbook-legend-items">
            {SHIFT_ORDER.map((sc) => {
              const info = shiftDict[sc] || {};
              return (
                <span key={sc} className="logbook-legend-item" title={info.description || ''}>
                  <span className={`logbook-shift-mini shift-${sc.toLowerCase()}`}>{sc}</span>
                  <span>
                    {info.label || sc}
                    {sc === 'R' ? ' (07.30–16.00/16.30)' : ''}
                    {sc === 'AK' ? ' (08.00–16.00)' : ''}
                  </span>
                </span>
              );
            })}
          </div>
        </div>
      </section>

      {/* Monthly Working Hours Recap Card */}
      <section className="ds-card logbook-recap-card">
        <div className="logbook-card-header-bar">
          <div className="logbook-recap-title-row">
            <Clock size={16} />
            <h3 className="logbook-card-title">
              Rekap Jam Dinas Bulan Ini ({monthNames[month - 1]} {year})
            </h3>
          </div>
          <span className="logbook-card-hint">
            Dinas Klimatologi (R/AK) dan Dinas Observasi (OBS) dihitung terpisah (8 jam/hari dinas)
          </span>
        </div>

        <div className="logbook-table-scroll">
          <table className="logbook-recap-table">
            <thead>
              <tr>
                <th className="logbook-col-recap-name">Nama Personel</th>
                <th>Peran</th>
                <th>Reguler (R)</th>
                <th>Analis (AK)</th>
                <th>Jam Klimat (R/AK)</th>
                <th>Dinas OBS</th>
                <th>Jam OBS</th>
                <th>Libur / Cuti</th>
                <th>Total Jam Kerja</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((p) => (
                <tr key={`recap-${p.id}`}>
                  <td className="logbook-recap-name-cell">
                    <strong>{p.full_name}</strong>
                  </td>
                  <td>
                    <span className={`logbook-role-pill role-${p.role}`}>
                      {p.role === 'ketua_tim' ? 'Ketua Tim' : 'Anggota'}
                    </span>
                  </td>
                  <td className="tabular-nums">{p.summary.r_days} hr</td>
                  <td className="tabular-nums">{p.summary.ak_days} hr</td>
                  <td className="tabular-nums">
                    <strong>{p.summary.klimat_hours.toFixed(1)} jam</strong>
                  </td>
                  <td className="tabular-nums">{p.summary.obs_days} hr</td>
                  <td className="tabular-nums">{p.summary.obs_hours.toFixed(1)} jam</td>
                  <td className="tabular-nums">{p.summary.off_days} hr</td>
                  <td className="tabular-nums">
                    <strong>{p.summary.total_work_hours.toFixed(1)} jam</strong>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
