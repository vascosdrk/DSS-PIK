import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  NotebookPen,
  CalendarDays,
  CheckCircle2,
  Clock,
  Award,
  Users,
  RefreshCw,
  AlertTriangle,
} from 'lucide-react';
import { API_ENDPOINTS, authFetch } from '../../config';
import LogbookMatrixTab from './LogbookMatrixTab';
import DutyScheduleTab from './DutyScheduleTab';

const MONTH_NAMES_ID = [
  'Januari',
  'Februari',
  'Maret',
  'April',
  'Mei',
  'Juni',
  'Juli',
  'Agustus',
  'September',
  'Oktober',
  'November',
  'Desember',
];

function getInitialYearMonth() {
  const now = new Date();
  const y = now.getFullYear();
  const m = now.getMonth() + 1;
  // Keep within valid operational range
  return { year: y >= 2025 && y <= 2030 ? y : 2027, month: m >= 1 && m <= 12 ? m : 1 };
}

export default function LogbookPage({ currentUser }) {
  const initYm = useMemo(() => getInitialYearMonth(), []);
  const [activeSubTab, setActiveSubTab] = useState('matrix'); // 'matrix' | 'schedule'
  const [year, setYear] = useState(initYm.year);
  const [month, setMonth] = useState(initYm.month);
  const [category, setCategory] = useState('ALL');
  const [kpiOnly, setKpiOnly] = useState(false);

  const [metaData, setMetaData] = useState(null);
  const [matrixData, setMatrixData] = useState(null);
  const [scheduleData, setScheduleData] = useState(null);

  const [loadingMatrix, setLoadingMatrix] = useState(false);
  const [loadingSchedule, setLoadingSchedule] = useState(false);
  const [errorMsg, setErrorMsg] = useState(null);

  const fetchMeta = useCallback(async () => {
    try {
      const res = await authFetch(API_ENDPOINTS.LOGBOOK_META);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setMetaData(data);
    } catch (err) {
      setErrorMsg(`Gagal memuat data referensi logbook: ${err.message}`);
    }
  }, []);

  const fetchMatrix = useCallback(async () => {
    setLoadingMatrix(true);
    setErrorMsg(null);
    try {
      const url = API_ENDPOINTS.LOGBOOK_MATRIX({
        year,
        month,
        category,
        kpi_only: kpiOnly ? 'true' : 'false',
      });
      const res = await authFetch(url);
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `HTTP ${res.status}`);
      }
      const data = await res.json();
      setMatrixData(data);
    } catch (err) {
      setErrorMsg(`Gagal memuat matriks logbook: ${err.message}`);
    } finally {
      setLoadingMatrix(false);
    }
  }, [year, month, category, kpiOnly]);

  const fetchSchedule = useCallback(async () => {
    setLoadingSchedule(true);
    setErrorMsg(null);
    try {
      const url = API_ENDPOINTS.LOGBOOK_SCHEDULE({ year, month });
      const res = await authFetch(url);
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `HTTP ${res.status}`);
      }
      const data = await res.json();
      setScheduleData(data);
    } catch (err) {
      setErrorMsg(`Gagal memuat jadwal dinas: ${err.message}`);
    } finally {
      setLoadingSchedule(false);
    }
  }, [year, month]);

  useEffect(() => {
    fetchMeta();
  }, [fetchMeta]);

  useEffect(() => {
    fetchMatrix();
  }, [fetchMatrix]);

  useEffect(() => {
    if (activeSubTab === 'schedule' || !scheduleData || scheduleData.year !== year || scheduleData.month !== month) {
      fetchSchedule();
    }
  }, [activeSubTab, year, month, fetchSchedule]);

  const handleRefreshAll = () => {
    fetchMatrix();
    fetchSchedule();
  };

  const handlePrevMonth = () => {
    if (month === 1) {
      setYear((y) => Math.max(2020, y - 1));
      setMonth(12);
    } else {
      setMonth((m) => m - 1);
    }
  };

  const handleNextMonth = () => {
    if (month === 12) {
      setYear((y) => Math.min(2100, y + 1));
      setMonth(1);
    } else {
      setMonth((m) => m + 1);
    }
  };

  const summary = matrixData?.summary || {
    total_entries: 0,
    kendala_count: 0,
    approved_paraf_count: 0,
    pending_paraf_count: 0,
    avg_kpi_score: null,
    kpi_evaluated_count: 0,
    excluded_fm_count: 0,
    on_duty_today: [],
  };

  const periodLabel = `${MONTH_NAMES_ID[month - 1] || ''} ${year}`;

  return (
    <div className="logbook-page">
      {/* Top Header Strip */}
      <section className="ds-card logbook-header-card">
        <div className="logbook-header-left">
          <div className="logbook-title-row">
            <NotebookPen size={20} className="logbook-title-icon" />
            <div>
              <h2 className="logbook-page-title">Logbook Operasional &amp; Jadwal Dinas</h2>
              <p className="logbook-page-subtitle">
                Tim Analisis &amp; Prakiraan Iklim (Tim API) · Periode {periodLabel}
              </p>
            </div>
          </div>
        </div>

        <div className="logbook-header-right">
          <div className="ds-segmented" role="tablist" aria-label="Sub-halaman Logbook">
            <button
              type="button"
              role="tab"
              aria-selected={activeSubTab === 'matrix'}
              className={`ds-segmented-btn ${activeSubTab === 'matrix' ? 'active' : ''}`}
              onClick={() => setActiveSubTab('matrix')}
            >
              <NotebookPen size={14} />
              <span>Matriks Logbook</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeSubTab === 'schedule'}
              className={`ds-segmented-btn ${activeSubTab === 'schedule' ? 'active' : ''}`}
              onClick={() => setActiveSubTab('schedule')}
            >
              <CalendarDays size={14} />
              <span>Jadwal Dinas</span>
            </button>
          </div>

          <button
            type="button"
            className="ds-btn-secondary logbook-refresh-btn"
            onClick={handleRefreshAll}
            disabled={loadingMatrix || loadingSchedule}
            title="Segarkan data logbook dan jadwal dinas"
          >
            <RefreshCw size={14} className={loadingMatrix || loadingSchedule ? 'spin-icon' : ''} />
            <span>Segarkan</span>
          </button>
        </div>
      </section>

      {errorMsg && (
        <div className="logbook-error-banner" role="alert">
          <AlertTriangle size={16} />
          <span>{errorMsg}</span>
        </div>
      )}

      {/* 4 Compact KPI Summary Cards */}
      <section className="logbook-kpi-grid" aria-label="Ringkasan Bulanan Logbook">
        <div className="ds-card logbook-kpi-card">
          <div className="logbook-kpi-top">
            <span className="logbook-kpi-label">Entri Bulan Ini</span>
            <span className="logbook-kpi-icon-badge tone-tint">
              <NotebookPen size={15} />
            </span>
          </div>
          <div className="logbook-kpi-value tabular-nums">{summary.total_entries}</div>
          <div className="logbook-kpi-meta">
            {summary.kendala_count > 0 ? (
              <span className="logbook-kpi-chip tone-danger">
                {summary.kendala_count} kendala tercatat
              </span>
            ) : (
              <span className="logbook-kpi-muted">Belum ada kendala bulan ini</span>
            )}
          </div>
        </div>

        <div className="ds-card logbook-kpi-card">
          <div className="logbook-kpi-top">
            <span className="logbook-kpi-label">Rata-rata Skor KPI Utama</span>
            <span className="logbook-kpi-icon-badge tone-gold">
              <Award size={15} />
            </span>
          </div>
          <div className="logbook-kpi-value tabular-nums">
            {summary.avg_kpi_score !== null && summary.avg_kpi_score !== undefined
              ? `${Number(summary.avg_kpi_score).toFixed(1)}%`
              : '—'}
          </div>
          <div className="logbook-kpi-meta">
            <span className="logbook-kpi-muted tabular-nums">
              {summary.kpi_evaluated_count} entri KPI dievaluasi
              {summary.excluded_fm_count > 0 ? ` · ${summary.excluded_fm_count} FM` : ''}
            </span>
          </div>
        </div>

        <div className="ds-card logbook-kpi-card">
          <div className="logbook-kpi-top">
            <span className="logbook-kpi-label">Status Paraf</span>
            <span className="logbook-kpi-icon-badge tone-emerald">
              <CheckCircle2 size={15} />
            </span>
          </div>
          <div className="logbook-kpi-value tabular-nums">
            {summary.approved_paraf_count}
            <span className="logbook-kpi-denom"> / {summary.total_entries}</span>
          </div>
          <div className="logbook-kpi-meta">
            {summary.pending_paraf_count > 0 ? (
              <span className="logbook-kpi-chip tone-amber tabular-nums">
                <Clock size={12} />
                {summary.pending_paraf_count} menunggu paraf
              </span>
            ) : summary.total_entries > 0 ? (
              <span className="logbook-kpi-chip tone-emerald">Semua entri disetujui</span>
            ) : (
              <span className="logbook-kpi-muted">Belum ada entri perlu paraf</span>
            )}
          </div>
        </div>

        <div className="ds-card logbook-kpi-card">
          <div className="logbook-kpi-top">
            <span className="logbook-kpi-label">Petugas On-Duty Hari Ini</span>
            <span className="logbook-kpi-icon-badge tone-sky">
              <Users size={15} />
            </span>
          </div>
          <div className="logbook-onduty-pills">
            {summary.on_duty_today && summary.on_duty_today.length > 0 ? (
              summary.on_duty_today.map((person) => (
                <span key={person.id} className="logbook-onduty-badge" title={`${person.full_name} (${person.shift_code})`}>
                  <span>{person.short_name}</span>
                  <span className={`logbook-shift-mini shift-${person.shift_code.toLowerCase()}`}>
                    {person.shift_code}
                  </span>
                </span>
              ))
            ) : (
              <span className="logbook-kpi-muted">Belum terjadwal R/AK hari ini</span>
            )}
          </div>
          <div className="logbook-kpi-meta">
            <span className="logbook-kpi-muted tabular-nums">
              Tanggal WIB: {matrixData?.today_wib || '—'}
            </span>
          </div>
        </div>
      </section>

      {/* Active Sub-Tab Body */}
      {activeSubTab === 'matrix' ? (
        <LogbookMatrixTab
          year={year}
          month={month}
          monthNames={MONTH_NAMES_ID}
          onChangeYear={setYear}
          onChangeMonth={setMonth}
          onPrevMonth={handlePrevMonth}
          onNextMonth={handleNextMonth}
          category={category}
          onChangeCategory={setCategory}
          kpiOnly={kpiOnly}
          onToggleKpiOnly={() => setKpiOnly((v) => !v)}
          matrixData={matrixData}
          metaData={metaData}
          loading={loadingMatrix}
          onDataChanged={fetchMatrix}
          currentUser={currentUser}
        />
      ) : (
        <DutyScheduleTab
          year={year}
          month={month}
          monthNames={MONTH_NAMES_ID}
          onChangeYear={setYear}
          onChangeMonth={setMonth}
          onPrevMonth={handlePrevMonth}
          onNextMonth={handleNextMonth}
          scheduleData={scheduleData}
          loading={loadingSchedule}
          onScheduleChanged={() => {
            fetchSchedule();
            fetchMatrix();
          }}
        />
      )}
    </div>
  );
}
