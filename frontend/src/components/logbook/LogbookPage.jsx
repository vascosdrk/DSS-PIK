import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  LayoutDashboard,
  NotebookPen,
  Briefcase,
  CalendarDays,
  FileSpreadsheet,
  RefreshCw,
  AlertTriangle,
  CheckCircle2,
  Clock,
  Award,
  Users,
} from 'lucide-react';
import { API_ENDPOINTS, authFetch } from '../../config';
import LogbookSummaryTab from './LogbookSummaryTab';
import LogbookMatrixTab from './LogbookMatrixTab';
import AdditionalActivitiesTab from './AdditionalActivitiesTab';
import DutyScheduleTab from './DutyScheduleTab';
import SkpRecapTab from './SkpRecapTab';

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
  return { year: y >= 2025 && y <= 2030 ? y : 2027, month: m >= 1 && m <= 12 ? m : 1 };
}

export default function LogbookPage({ currentUser }) {
  const initYm = useMemo(() => getInitialYearMonth(), []);
  // 4 Phase 2 Sub-Tabs: 'summary' (default) | 'matrix' | 'additional' | 'schedule_skp'
  const [activeSubTab, setActiveSubTab] = useState('summary');
  const [scheduleInnerTab, setScheduleInnerTab] = useState('schedule'); // 'schedule' | 'skp'

  const [year, setYear] = useState(initYm.year);
  const [month, setMonth] = useState(initYm.month);
  const [category, setCategory] = useState('ALL');
  const [kpiOnly, setKpiOnly] = useState(false);
  const [skpPersonnelId, setSkpPersonnelId] = useState('ALL');
  const [jumpTarget, setJumpTarget] = useState(null); // { activityId, entryDate, nonce }

  const [metaData, setMetaData] = useState(null);
  const [dashboardData, setDashboardData] = useState(null);
  const [matrixData, setMatrixData] = useState(null);
  const [scheduleData, setScheduleData] = useState(null);
  const [skpData, setSkpData] = useState(null);
  const [suggestions, setSuggestions] = useState([]);

  const [loadingDashboard, setLoadingDashboard] = useState(false);
  const [loadingMatrix, setLoadingMatrix] = useState(false);
  const [loadingSchedule, setLoadingSchedule] = useState(false);
  const [loadingSkp, setLoadingSkp] = useState(false);
  const [exportingExcel, setExportingExcel] = useState(false);
  const [errorMsg, setErrorMsg] = useState(null);

  const fetchMeta = useCallback(async () => {
    try {
      const res = await authFetch(API_ENDPOINTS.LOGBOOK_META);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setMetaData(await res.json());
    } catch (err) {
      setErrorMsg(`Gagal memuat data referensi logbook: ${err.message}`);
    }
  }, []);

  const fetchDashboard = useCallback(async () => {
    setLoadingDashboard(true);
    setErrorMsg(null);
    try {
      const res = await authFetch(API_ENDPOINTS.LOGBOOK_DASHBOARD({ year, month }));
      if (!res.ok) {
        const b = await res.json().catch(() => ({}));
        throw new Error(b.detail || `HTTP ${res.status}`);
      }
      setDashboardData(await res.json());
    } catch (err) {
      setErrorMsg(`Gagal memuat ringkasan logbook: ${err.message}`);
    } finally {
      setLoadingDashboard(false);
    }
  }, [year, month]);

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
      setMatrixData(await res.json());
    } catch (err) {
      setErrorMsg(`Gagal memuat matriks logbook: ${err.message}`);
    } finally {
      setLoadingMatrix(false);
    }
  }, [year, month, category, kpiOnly]);

  const fetchSuggestions = useCallback(async () => {
    try {
      const res = await authFetch(API_ENDPOINTS.LOGBOOK_DSSPIK_SUGGESTIONS());
      if (res.ok) {
        const data = await res.json();
        setSuggestions(data.suggestions || []);
      }
    } catch {
      // Non-blocking helper; ignore silently
    }
  }, []);

  const fetchSchedule = useCallback(async () => {
    setLoadingSchedule(true);
    setErrorMsg(null);
    try {
      const res = await authFetch(API_ENDPOINTS.LOGBOOK_SCHEDULE({ year, month }));
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `HTTP ${res.status}`);
      }
      setScheduleData(await res.json());
    } catch (err) {
      setErrorMsg(`Gagal memuat jadwal dinas: ${err.message}`);
    } finally {
      setLoadingSchedule(false);
    }
  }, [year, month]);

  const fetchSkp = useCallback(async () => {
    setLoadingSkp(true);
    setErrorMsg(null);
    try {
      const res = await authFetch(
        API_ENDPOINTS.LOGBOOK_SKP({ year, personnel_id: skpPersonnelId })
      );
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `HTTP ${res.status}`);
      }
      setSkpData(await res.json());
    } catch (err) {
      setErrorMsg(`Gagal memuat rekap SKP: ${err.message}`);
    } finally {
      setLoadingSkp(false);
    }
  }, [year, skpPersonnelId]);

  useEffect(() => {
    fetchMeta();
    fetchSuggestions();
  }, [fetchMeta, fetchSuggestions]);

  useEffect(() => {
    if (activeSubTab === 'summary') fetchDashboard();
  }, [activeSubTab, fetchDashboard]);

  useEffect(() => {
    if (activeSubTab === 'matrix') {
      fetchMatrix();
      fetchSuggestions();
    }
  }, [activeSubTab, fetchMatrix, fetchSuggestions]);

  useEffect(() => {
    if (activeSubTab === 'schedule_skp') {
      if (scheduleInnerTab === 'schedule') fetchSchedule();
      else fetchSkp();
    }
  }, [activeSubTab, scheduleInnerTab, fetchSchedule, fetchSkp]);

  const handleRefreshAll = () => {
    fetchDashboard();
    fetchMatrix();
    fetchSchedule();
    fetchSkp();
    fetchSuggestions();
  };

  const handleExportExcel = async () => {
    setExportingExcel(true);
    setErrorMsg(null);
    try {
      const res = await authFetch(API_ENDPOINTS.LOGBOOK_EXPORT_EXCEL({ year, month }));
      if (!res.ok) {
        const b = await res.json().catch(() => ({}));
        throw new Error(b.detail || `HTTP ${res.status}`);
      }
      const blob = await res.blob();
      const cd = res.headers.get('Content-Disposition') || '';
      const match = cd.match(/filename="?([^"]+)"?/i);
      const fname = match ? match[1] : `Logbook_SKP_BMKG_Kepri_${year}_${String(month).padStart(2, '0')}.xlsx`;
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = fname;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(url);
    } catch (err) {
      setErrorMsg(`Gagal mengunduh Excel Logbook & SKP: ${err.message}`);
    } finally {
      setExportingExcel(false);
    }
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

  const handleNavigateTab = (tabId, innerTab) => {
    setActiveSubTab(tabId);
    if (tabId === 'schedule_skp' && innerTab) {
      setScheduleInnerTab(innerTab);
    }
  };

  const handleJumpToKendala = (kendalaItem) => {
    setCategory('ALL');
    setKpiOnly(false);
    setActiveSubTab('matrix');
    setJumpTarget({
      activityId: kendalaItem.activity_id,
      entryDate: kendalaItem.entry_date,
      nonce: Date.now(),
    });
  };

  const matrixSummary = matrixData?.summary || {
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
  const isAnyLoading = loadingDashboard || loadingMatrix || loadingSchedule || loadingSkp;

  return (
    <div className="logbook-page">
      {/* Top Workspace Navigation Header */}
      <section className="ds-card logbook-header-card">
        <div className="logbook-header-left">
          <div className="logbook-title-row">
            <NotebookPen size={20} className="logbook-title-icon" />
            <div>
              <h2 className="logbook-page-title">Logbook Operasional &amp; SKP Tim API</h2>
              <p className="logbook-page-subtitle">
                Stasiun Meteorologi Kelas II Raja Haji Fisabilillah Tanjungpinang · Periode {periodLabel}
              </p>
            </div>
          </div>
        </div>

        <div className="logbook-header-right">
          <div className="ds-segmented logbook-wrap-segmented" role="tablist" aria-label="Sub-halaman Logbook">
            <button
              type="button"
              role="tab"
              aria-selected={activeSubTab === 'summary'}
              className={`ds-segmented-btn ${activeSubTab === 'summary' ? 'active' : ''}`}
              onClick={() => setActiveSubTab('summary')}
            >
              <LayoutDashboard size={14} />
              <span>Ringkasan</span>
            </button>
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
              aria-selected={activeSubTab === 'additional'}
              className={`ds-segmented-btn ${activeSubTab === 'additional' ? 'active' : ''}`}
              onClick={() => setActiveSubTab('additional')}
            >
              <Briefcase size={14} />
              <span>Tambahan &amp; Progres 2027</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeSubTab === 'schedule_skp'}
              className={`ds-segmented-btn ${activeSubTab === 'schedule_skp' ? 'active' : ''}`}
              onClick={() => setActiveSubTab('schedule_skp')}
            >
              <CalendarDays size={14} />
              <span>Jadwal Dinas &amp; SKP</span>
            </button>
          </div>

          <button
            type="button"
            className="ds-btn-secondary logbook-refresh-btn"
            onClick={handleRefreshAll}
            disabled={isAnyLoading}
            title="Segarkan seluruh data logbook"
          >
            <RefreshCw size={14} className={isAnyLoading ? 'spin-icon' : ''} />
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

      {/* SUB-TAB 1: RINGKASAN ANALITIK */}
      {activeSubTab === 'summary' && (
        <LogbookSummaryTab
          year={year}
          month={month}
          monthNames={MONTH_NAMES_ID}
          onChangeYear={setYear}
          onChangeMonth={setMonth}
          onPrevMonth={handlePrevMonth}
          onNextMonth={handleNextMonth}
          dashboardData={dashboardData}
          loading={loadingDashboard}
          exportingExcel={exportingExcel}
          onExportExcel={handleExportExcel}
          onNavigateTab={handleNavigateTab}
          onJumpToKendala={handleJumpToKendala}
        />
      )}

      {/* SUB-TAB 2: MATRIKS LOGBOOK (with compact operational KPI strip) */}
      {activeSubTab === 'matrix' && (
        <>
          <section className="logbook-kpi-grid" aria-label="Ringkasan Matriks Bulan Ini">
            <div className="ds-card logbook-kpi-card">
              <div className="logbook-kpi-top">
                <span className="logbook-kpi-label">Entri Bulan Ini</span>
                <span className="logbook-kpi-icon-badge tone-tint">
                  <NotebookPen size={15} />
                </span>
              </div>
              <div className="logbook-kpi-value tabular-nums">{matrixSummary.total_entries}</div>
              <div className="logbook-kpi-meta">
                {matrixSummary.kendala_count > 0 ? (
                  <span className="logbook-kpi-chip tone-danger">
                    {matrixSummary.kendala_count} kendala tercatat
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
                {matrixSummary.avg_kpi_score !== null && matrixSummary.avg_kpi_score !== undefined
                  ? `${Number(matrixSummary.avg_kpi_score).toFixed(1)}%`
                  : '—'}
              </div>
              <div className="logbook-kpi-meta">
                <span className="logbook-kpi-muted tabular-nums">
                  {matrixSummary.kpi_evaluated_count} entri KPI dievaluasi
                  {matrixSummary.excluded_fm_count > 0 ? ` · ${matrixSummary.excluded_fm_count} FM` : ''}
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
                {matrixSummary.approved_paraf_count}
                <span className="logbook-kpi-denom"> / {matrixSummary.total_entries}</span>
              </div>
              <div className="logbook-kpi-meta">
                {matrixSummary.pending_paraf_count > 0 ? (
                  <span className="logbook-kpi-chip tone-amber tabular-nums">
                    <Clock size={12} />
                    {matrixSummary.pending_paraf_count} menunggu paraf
                  </span>
                ) : matrixSummary.total_entries > 0 ? (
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
                {matrixSummary.on_duty_today && matrixSummary.on_duty_today.length > 0 ? (
                  matrixSummary.on_duty_today.map((person) => (
                    <span
                      key={person.id}
                      className="logbook-onduty-badge"
                      title={`${person.full_name} (${person.shift_code})`}
                    >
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
            suggestions={suggestions}
            jumpTarget={jumpTarget}
            onClearJumpTarget={() => setJumpTarget(null)}
            onDataChanged={() => {
              fetchMatrix();
              fetchSuggestions();
              fetchDashboard();
            }}
            currentUser={currentUser}
          />
        </>
      )}

      {/* SUB-TAB 3: TAMBAHAN & PROGRES 2027 */}
      {activeSubTab === 'additional' && (
        <AdditionalActivitiesTab
          year={year}
          monthNames={MONTH_NAMES_ID}
          personnel={metaData?.personnel || []}
          onAnyChanged={() => {
            fetchDashboard();
            fetchMatrix();
            fetchSkp();
          }}
        />
      )}

      {/* SUB-TAB 4: JADWAL DINAS & SKP */}
      {activeSubTab === 'schedule_skp' && (
        <div className="logbook-schedule-skp-wrap">
          <div className="logbook-inner-tab-row">
            <div className="ds-segmented" role="tablist" aria-label="Jadwal Dinas atau Rekap SKP">
              <button
                type="button"
                role="tab"
                aria-selected={scheduleInnerTab === 'schedule'}
                className={`ds-segmented-btn ${scheduleInnerTab === 'schedule' ? 'active' : ''}`}
                onClick={() => setScheduleInnerTab('schedule')}
              >
                <CalendarDays size={14} />
                <span>Jadwal Dinas</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={scheduleInnerTab === 'skp'}
                className={`ds-segmented-btn ${scheduleInnerTab === 'skp' ? 'active' : ''}`}
                onClick={() => setScheduleInnerTab('skp')}
              >
                <FileSpreadsheet size={14} />
                <span>Rekap SKP &amp; e-Kinerja</span>
              </button>
            </div>
          </div>

          {scheduleInnerTab === 'schedule' ? (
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
                fetchDashboard();
              }}
            />
          ) : (
            <SkpRecapTab
              year={year}
              onChangeYear={setYear}
              personnelId={skpPersonnelId}
              onChangePersonnelId={setSkpPersonnelId}
              skpData={skpData}
              loading={loadingSkp}
              exportingExcel={exportingExcel}
              onExportExcel={handleExportExcel}
            />
          )}
        </div>
      )}
    </div>
  );
}
