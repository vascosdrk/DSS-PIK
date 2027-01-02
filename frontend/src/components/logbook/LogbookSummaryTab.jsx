import React from 'react';
import {
  ChevronLeft,
  ChevronRight,
  Download,
  NotebookPen,
  CalendarDays,
  Award,
  BookMarked,
  Briefcase,
  AlertOctagon,
  ArrowUpRight,
  Clock,
  CheckCircle2,
} from 'lucide-react';
import { buildDescendingYears } from '../../utils/wibTime';

const YEAR_OPTIONS = buildDescendingYears({ minYear: 2025, futurePadding: 2 }).reverse();

const CAT_COLORS = {
  HARIAN: { stroke: '#7AB3E0', label: 'Harian' },
  DASARIAN: { stroke: '#34D399', label: 'Dasarian' },
  BULANAN: { stroke: '#FBBF24', label: 'Bulanan' },
  MUSIMAN: { stroke: '#A78BFA', label: 'Musiman' },
};

export default function LogbookSummaryTab({
  year,
  month,
  monthNames,
  onChangeYear,
  onChangeMonth,
  onPrevMonth,
  onNextMonth,
  dashboardData,
  loading,
  exportingExcel,
  onExportExcel,
  onNavigateTab,
  onJumpToKendala,
}) {
  const kpis = dashboardData?.kpis || {
    month_entries_total: 0,
    month_kendala_count: 0,
    quarter_index: Math.floor((month - 1) / 3) + 1,
    quarter_kpi_avg_pct: null,
    quarter_kpi_evaluated: 0,
    bulletin_done_count: 0,
    bulletin_total: 12,
    bulletin_pct: 0,
    inspection_khusus_done_stations: 0,
    inspection_khusus_total_stations: 17,
    inspection_rutin_done_count: 0,
    inspection_rutin_total_count: 6,
    inspection_pct: 0,
    external_total_year: 0,
    external_month_count: 0,
  };

  const trend = dashboardData?.monthly_trend || [];
  const composition = dashboardData?.category_composition || [];
  const personnelSkp = dashboardData?.personnel_skp_progress || [];
  const personnelDuty = dashboardData?.personnel_duty_hours || [];
  const kendalaList = dashboardData?.kendala_list || [];

  const maxTrendVal = Math.max(1, ...trend.map((t) => t.total || 0));
  const maxDutyHours = Math.max(160, ...personnelDuty.map((p) => p.climate_hours || p.obs_hours || 0));

  // SVG Donut math
  const donutTotal = composition.reduce((acc, c) => acc + (c.count || 0), 0);
  const radius = 52;
  const circumference = 2 * Math.PI * radius;
  let runningOffset = 0;

  return (
    <div className="logbook-summary-section">
      {/* Header Control Bar (1 sole tinted CTA: Ekspor Excel SKP) */}
      <section className="ds-card logbook-toolbar-card">
        <div className="logbook-toolbar-row">
          <div>
            <h3 className="logbook-card-title">Ringkasan Operasional Klimatologi</h3>
            <p className="logbook-card-hint">
              Analitik capaian logbook, skor ketepatan waktu Triwulan {kpis.quarter_index}, progres 2027, dan jam dinas Tim API.
            </p>
          </div>

          <div className="logbook-toolbar-actions">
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
                aria-label="Pilih Bulan Ringkasan"
              >
                {monthNames.map((label, idx) => (
                  <option key={label} value={idx + 1}>
                    {label}
                  </option>
                ))}
              </select>
              <select
                className="logbook-select tabular-nums"
                value={year}
                onChange={(e) => onChangeYear(Number(e.target.value))}
                aria-label="Pilih Tahun Ringkasan"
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

            <button
              type="button"
              className="ds-btn-secondary"
              onClick={() => onNavigateTab('matrix')}
            >
              <NotebookPen size={14} />
              <span>Matriks Logbook</span>
            </button>

            <button
              type="button"
              className="ds-btn-secondary"
              onClick={() => onNavigateTab('schedule_skp', 'schedule')}
            >
              <CalendarDays size={14} />
              <span>Jadwal Dinas</span>
            </button>

            <button
              type="button"
              className="ds-btn-primary"
              onClick={onExportExcel}
              disabled={exportingExcel}
            >
              <Download size={14} />
              <span>{exportingExcel ? 'Menyiapkan Excel...' : 'Ekspor Excel SKP'}</span>
            </button>
          </div>
        </div>
      </section>

      {/* 4 Compact Analytics KPI Cards */}
      <section className="logbook-kpi-grid" aria-label="KPI Ringkasan Operasional">
        <div className="ds-card logbook-kpi-card">
          <div className="logbook-kpi-top">
            <span className="logbook-kpi-label">Entri Bulan Ini</span>
            <span className="logbook-kpi-icon-badge tone-tint">
              <NotebookPen size={15} />
            </span>
          </div>
          <div className="logbook-kpi-value tabular-nums">{kpis.month_entries_total}</div>
          <div className="logbook-kpi-meta">
            {kpis.month_kendala_count > 0 ? (
              <span className="logbook-kpi-chip tone-danger tabular-nums">
                {kpis.month_kendala_count} kendala tercatat
              </span>
            ) : (
              <span className="logbook-kpi-muted">Tidak ada kendala di bulan ini</span>
            )}
          </div>
        </div>

        <div className="ds-card logbook-kpi-card">
          <div className="logbook-kpi-top">
            <span className="logbook-kpi-label">Rata-rata KPI (TW {kpis.quarter_index})</span>
            <span className="logbook-kpi-icon-badge tone-gold">
              <Award size={15} />
            </span>
          </div>
          <div className="logbook-kpi-value tabular-nums">
            {kpis.quarter_kpi_avg_pct !== null && kpis.quarter_kpi_avg_pct !== undefined
              ? `${Number(kpis.quarter_kpi_avg_pct).toFixed(1)}%`
              : '—'}
          </div>
          <div className="logbook-kpi-meta">
            <span className="logbook-kpi-muted tabular-nums">
              10 KPI Matriks + SLA Data · {kpis.quarter_kpi_evaluated} evaluasi
            </span>
          </div>
        </div>

        <div className="ds-card logbook-kpi-card">
          <div className="logbook-kpi-top">
            <span className="logbook-kpi-label">Buletin &amp; Inspeksi PHK</span>
            <span className="logbook-kpi-icon-badge tone-emerald">
              <BookMarked size={15} />
            </span>
          </div>
          <div className="logbook-kpi-value tabular-nums">
            {kpis.bulletin_done_count}
            <span className="logbook-kpi-denom"> / {kpis.bulletin_total} blt</span>
          </div>
          <div className="logbook-kpi-meta">
            <span className="logbook-kpi-muted tabular-nums">
              PHK Khusus {kpis.inspection_khusus_done_stations}/{kpis.inspection_khusus_total_stations} pos · Rutin {kpis.inspection_rutin_done_count}/{kpis.inspection_rutin_total_count}
            </span>
          </div>
        </div>

        <div className="ds-card logbook-kpi-card">
          <div className="logbook-kpi-top">
            <span className="logbook-kpi-label">Layanan &amp; Eksternal</span>
            <span className="logbook-kpi-icon-badge tone-sky">
              <Briefcase size={15} />
            </span>
          </div>
          <div className="logbook-kpi-value tabular-nums">{kpis.external_total_year}</div>
          <div className="logbook-kpi-meta">
            <span className="logbook-kpi-muted tabular-nums">
              {kpis.external_month_count} kegiatan pada {monthNames[month - 1]} {year}
            </span>
          </div>
        </div>
      </section>

      {/* Charts Row: 12-Month Interactive Bar Trend + Category Donut */}
      <section className="logbook-analytics-grid">
        <div className="ds-card logbook-chart-card">
          <div className="logbook-chart-head">
            <div>
              <h4 className="logbook-card-title">Tren Aktivitas Logbook ({year})</h4>
              <p className="logbook-card-hint">
                Klik batang bulan untuk berpindah ke bulan tersebut secara langsung.
              </p>
            </div>
            <div className="logbook-chart-legend-inline">
              <span className="logbook-dot-legend">
                <i className="dot-selesai" /> Selesai
              </span>
              <span className="logbook-dot-legend">
                <i className="dot-kendala" /> Kendala
              </span>
            </div>
          </div>

          <div className="logbook-bar-chart" role="list" aria-label="Grafik tren bulanan">
            {trend.map((item) => {
              const totalPct = item.total > 0 ? Math.max(8, (item.total / maxTrendVal) * 100) : 0;
              const kendalaRatio = item.total > 0 ? (item.kendala / item.total) * 100 : 0;
              const isSelected = item.month === month;
              return (
                <button
                  key={item.month}
                  type="button"
                  className={`logbook-bar-col ${isSelected ? 'is-active' : ''}`}
                  onClick={() => onChangeMonth(item.month)}
                  title={`${monthNames[item.month - 1]} ${year}: ${item.selesai} selesai, ${item.kendala} kendala (total ${item.total})`}
                >
                  <span className="logbook-bar-val tabular-nums">
                    {item.total > 0 ? item.total : ''}
                  </span>
                  <div className="logbook-bar-track">
                    <div
                      className="logbook-bar-stack"
                      style={{ height: `${totalPct}%` }}
                    >
                      {item.kendala > 0 && (
                        <div
                          className="logbook-bar-seg-kendala"
                          style={{ height: `${Math.max(14, kendalaRatio)}%` }}
                        />
                      )}
                      <div className="logbook-bar-seg-selesai" />
                    </div>
                  </div>
                  <span className="logbook-bar-label">{item.label}</span>
                </button>
              );
            })}
          </div>
        </div>

        <div className="ds-card logbook-chart-card">
          <div className="logbook-chart-head">
            <div>
              <h4 className="logbook-card-title">
                Komposisi Logbook ({monthNames[month - 1]} {year})
              </h4>
              <p className="logbook-card-hint">Sebaran entri menurut frekuensi kegiatan.</p>
            </div>
          </div>

          <div className="logbook-donut-wrap">
            <svg viewBox="0 0 140 140" className="logbook-donut-svg" aria-label="Diagram Donat Komposisi Logbook">
              <circle
                cx="70"
                cy="70"
                r={radius}
                fill="none"
                stroke="var(--separator)"
                strokeWidth="16"
              />
              {donutTotal > 0 &&
                composition.map((seg) => {
                  if (!seg.count) return null;
                  const frac = seg.count / donutTotal;
                  const dashLen = frac * circumference;
                  const dashOffset = -runningOffset;
                  runningOffset += dashLen;
                  const color = CAT_COLORS[seg.category]?.stroke || '#7AB3E0';
                  return (
                    <circle
                      key={seg.category}
                      cx="70"
                      cy="70"
                      r={radius}
                      fill="none"
                      stroke={color}
                      strokeWidth="16"
                      strokeDasharray={`${dashLen} ${circumference - dashLen}`}
                      strokeDashoffset={dashOffset}
                      transform="rotate(-90 70 70)"
                    />
                  );
                })}
              <text x="70" y="66" textAnchor="middle" className="logbook-donut-total tabular-nums">
                {donutTotal}
              </text>
              <text x="70" y="83" textAnchor="middle" className="logbook-donut-sub">
                Total Entri
              </text>
            </svg>

            <div className="logbook-donut-legend">
              {composition.map((seg) => {
                const info = CAT_COLORS[seg.category] || { stroke: '#7AB3E0', label: seg.category };
                return (
                  <div key={seg.category} className="logbook-donut-legend-row">
                    <span className="logbook-donut-legend-name">
                      <i style={{ backgroundColor: info.stroke }} />
                      {info.label}
                    </span>
                    <span className="logbook-donut-legend-val tabular-nums">
                      <strong>{seg.count}</strong> ({seg.pct.toFixed(1)}%)
                    </span>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </section>

      {/* Progress Row: Personnel KPI (Quarter) + Monthly Duty Hours & 2027 Trackers */}
      <section className="logbook-analytics-grid">
        <div className="ds-card logbook-chart-card">
          <div className="logbook-chart-head">
            <div>
              <h4 className="logbook-card-title">
                Capaian KPI &amp; Partisipasi Pegawai (TW {kpis.quarter_index})
              </h4>
              <p className="logbook-card-hint">
                Rata-rata ketepatan waktu KPI Utama serta jumlah hari aktif tercatat pada triwulan ini.
              </p>
            </div>
          </div>

          <div className="logbook-progress-list">
            {personnelSkp.map((p) => {
              const pct = p.kpi_avg_pct !== null && p.kpi_avg_pct !== undefined ? p.kpi_avg_pct : 0;
              return (
                <div key={p.id} className="logbook-progress-row">
                  <div className="logbook-progress-meta">
                    <span className="logbook-progress-name">{p.short_name}</span>
                    <span className="logbook-progress-stats tabular-nums">
                      <strong>{p.kpi_avg_pct !== null ? `${p.kpi_avg_pct.toFixed(1)}%` : '—'}</strong>
                      <span className="logbook-kpi-muted">
                        {' '}· {p.active_days} hr aktif ({p.participations} entri)
                      </span>
                    </span>
                  </div>
                  <div className="logbook-progress-track">
                    <div
                      className={`logbook-progress-fill ${
                        pct >= 90 ? 'tone-emerald' : pct >= 60 ? 'tone-amber' : 'tone-tint'
                      }`}
                      style={{ width: `${Math.min(100, Math.max(0, pct))}%` }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        <div className="ds-card logbook-chart-card">
          <div className="logbook-chart-head">
            <div>
              <h4 className="logbook-card-title">
                Jam Dinas Personel ({monthNames[month - 1]} {year})
              </h4>
              <p className="logbook-card-hint">
                Perbandingan jam dinas Klimatologi (R/AK) dan Observasi (OBS) bulan aktif.
              </p>
            </div>
          </div>

          <div className="logbook-progress-list">
            {personnelDuty.map((p) => {
              const isObsOnly = p.climate_hours === 0 && p.obs_days > 0;
              const hoursVal = isObsOnly ? p.obs_hours : p.climate_hours;
              const barPct = Math.min(100, (hoursVal / maxDutyHours) * 100);
              return (
                <div key={p.id} className="logbook-progress-row">
                  <div className="logbook-progress-meta">
                    <span className="logbook-progress-name">
                      {p.short_name}
                      {isObsOnly && <span className="logbook-shift-mini shift-obs">OBS</span>}
                    </span>
                    <span className="logbook-progress-stats tabular-nums">
                      {isObsOnly ? (
                        <>
                          <strong>{p.obs_hours.toFixed(0)} jam</strong>
                          <span className="logbook-kpi-muted"> ({p.obs_days} hr OBS)</span>
                        </>
                      ) : (
                        <>
                          <strong>{p.climate_hours.toFixed(0)} jam</strong>
                          <span className="logbook-kpi-muted"> ({p.climate_days} hr R/AK)</span>
                        </>
                      )}
                    </span>
                  </div>
                  <div className="logbook-progress-track">
                    <div
                      className={`logbook-progress-fill ${isObsOnly ? 'tone-purple' : 'tone-tint'}`}
                      style={{ width: `${barPct}%` }}
                    />
                  </div>
                </div>
              );
            })}
          </div>

          {/* Bottom 2027 Tracker Progress Strips */}
          <div className="logbook-tracker-strips">
            <div className="logbook-progress-row">
              <div className="logbook-progress-meta">
                <span className="logbook-progress-name">Progres Buletin {year}</span>
                <span className="logbook-progress-stats tabular-nums">
                  <strong>{kpis.bulletin_pct.toFixed(1)}%</strong> ({kpis.bulletin_done_count}/{kpis.bulletin_total})
                </span>
              </div>
              <div className="logbook-progress-track">
                <div className="logbook-progress-fill tone-emerald" style={{ width: `${kpis.bulletin_pct}%` }} />
              </div>
            </div>
            <div className="logbook-progress-row">
              <div className="logbook-progress-meta">
                <span className="logbook-progress-name">Progres Inspeksi PHK {year}</span>
                <span className="logbook-progress-stats tabular-nums">
                  <strong>{kpis.inspection_pct.toFixed(1)}%</strong>
                </span>
              </div>
              <div className="logbook-progress-track">
                <div className="logbook-progress-fill tone-amber" style={{ width: `${kpis.inspection_pct}%` }} />
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Bottom Card: Operational Kendala Notes */}
      <section className="ds-card logbook-kendala-card">
        <div className="logbook-card-header-bar">
          <div className="logbook-recap-title-row">
            <AlertOctagon size={16} />
            <h4 className="logbook-card-title">
              Catatan Kendala Operasional ({monthNames[month - 1]} {year})
            </h4>
          </div>
          <span className="logbook-card-hint">
            Klik baris kendala untuk langsung meninjau atau memaraf entri di Matriks Logbook.
          </span>
        </div>

        {loading && !dashboardData ? (
          <div className="logbook-empty-state">Memuat analitik ringkasan...</div>
        ) : kendalaList.length === 0 ? (
          <div className="logbook-empty-state logbook-empty-ok">
            <CheckCircle2 size={16} />
            <span>Tidak ada kendala operasional yang tercatat pada {monthNames[month - 1]} {year}.</span>
          </div>
        ) : (
          <div className="logbook-kendala-list">
            {kendalaList.map((k) => (
              <button
                key={k.id}
                type="button"
                className="logbook-kendala-item"
                onClick={() => onJumpToKendala && onJumpToKendala(k)}
              >
                <div className="logbook-kendala-item-left">
                  <span className="logbook-date-pill tabular-nums">{k.entry_date}</span>
                  <span className="logbook-cat-pill">{k.category}</span>
                  <div className="logbook-kendala-item-text">
                    <strong>{k.activity_description}</strong>
                    {k.kendala_note && <span>{k.kendala_note}</span>}
                  </div>
                </div>
                <div className="logbook-kendala-item-right">
                  <span className="logbook-kpi-chip tone-danger">{k.kendala_category}</span>
                  {k.exclude_from_kpi && (
                    <span className="logbook-paraf-pill approved">
                      Force Majeure{k.paraf_status === 'APPROVED' ? ' · Disetujui' : ' · Pending'}
                    </span>
                  )}
                  <ArrowUpRight size={15} className="logbook-jump-icon" />
                </div>
              </button>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
