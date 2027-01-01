import React, { useState } from 'react';
import {
  Database,
  Calendar,
  Map,
  Sparkles,
  AlertTriangle,
  CheckCircle2,
  AlertCircle,
  Clock,
  Radio,
  ChevronDown,
  ChevronUp,
  ChevronRight,
  ArrowUpRight,
} from 'lucide-react';
import PeriodSelector from './PeriodSelector';

export default function SimulationBanner({
  meta,
  periods = [],
  selectedPeriodId,
  periodMode = 'auto',
  serverTime = null,
  onSelectPeriod,
  onSwitchToRealtime,
  periodLoading = false,
  onOpenOfficialMap,
  readinessInfo = null,
  onNavigateDataCenter,
  pipelineSteps = [],
}) {
  const [warningExpanded, setWarningExpanded] = useState(false);
  if (!meta && (!periods || periods.length === 0)) return null;

  const formatDateIndo = (dateStr) => {
    if (!dateStr || dateStr === 'TIDAK_TERSEDIA') return '-';
    try {
      const [year, month, day] = dateStr.split('-');
      const months = [
        'Januari', 'Februari', 'Maret', 'April', 'Mei', 'Juni',
        'Juli', 'Agustus', 'September', 'Oktober', 'November', 'Desember'
      ];
      return `${parseInt(day, 10)} ${months[parseInt(month, 10) - 1]} ${year}`;
    } catch {
      return dateStr;
    }
  };

  const cutoffFormatted = meta?.observation_cutoff
    ? formatDateIndo(meta.observation_cutoff)
    : (readinessInfo?.observation_cutoff_date ? formatDateIndo(readinessInfo.observation_cutoff_date) : 'Memuat...');

  const latestObsFormatted = readinessInfo?.latest_observation_date
    ? formatDateIndo(readinessInfo.latest_observation_date)
    : '-';

  const issueFormatted = meta?.forecast_issue
    ? formatDateIndo(meta.forecast_issue)
    : (readinessInfo?.forecast_issue_date ? formatDateIndo(readinessInfo.forecast_issue_date) : '-');

  const currentPeriod = periods.find((p) => p.period_id === selectedPeriodId);
  const isForecastPeriod = Boolean(currentPeriod?.is_forecast || meta?.is_forecast || selectedPeriodId?.includes('[Prakiraan]'));

  // Readiness Status Styling
  const readinessStatus = readinessInfo?.evaluation_readiness_status || 'READY';
  const isLagging = Boolean(readinessInfo?.is_lagging);
  const coveragePct = readinessInfo?.coverage_percentage != null ? readinessInfo.coverage_percentage : 100;

  let readinessBadge = (
    <span className="readiness-status-badge badge-ready" title="Seluruh parameter data lengkap dan terverifikasi">
      <CheckCircle2 size={12} />
      <span>Siap ({coveragePct}%)</span>
    </span>
  );

  if (isLagging || readinessStatus === 'LAGGING') {
    readinessBadge = (
      <button
        type="button"
        className="readiness-status-badge badge-lagging readiness-clickable-badge"
        onClick={() => onNavigateDataCenter && onNavigateDataCenter('rainfall')}
        title="Klik untuk perbarui data curah hujan di Pusat Data"
      >
        <AlertTriangle size={12} />
        <span>Data Tertinggal</span>
        <ArrowUpRight size={11} className="opacity-80" />
      </button>
    );
  } else if (readinessStatus === 'PARTIAL') {
    readinessBadge = (
      <button
        type="button"
        className="readiness-status-badge badge-partial readiness-clickable-badge"
        onClick={() => onNavigateDataCenter && onNavigateDataCenter('rainfall')}
        title="Klik untuk perbarui data curah hujan di Pusat Data"
      >
        <AlertCircle size={12} />
        <span>Parsial ({coveragePct}%)</span>
        <ArrowUpRight size={11} className="opacity-80" />
      </button>
    );
  } else if (readinessStatus === 'NOT_READY') {
    readinessBadge = (
      <button
        type="button"
        className="readiness-status-badge badge-not-ready readiness-clickable-badge"
        onClick={() => onNavigateDataCenter && onNavigateDataCenter('rainfall')}
        title="Klik untuk perbarui data curah hujan di Pusat Data"
      >
        <AlertCircle size={12} />
        <span>Belum Siap</span>
        <ArrowUpRight size={11} className="opacity-80" />
      </button>
    );
  }

  return (
    <div className="institutional-banner compact-operational-bar">
      <div className="banner-controls-group">
        <PeriodSelector
          periods={periods}
          selectedPeriodId={selectedPeriodId}
          periodMode={periodMode}
          onSelectPeriod={onSelectPeriod}
          onSwitchToRealtime={onSwitchToRealtime}
          loading={periodLoading}
        />

        <div className="period-metadata-grid">
          <div className="period-meta-card">
            <div className="period-meta-label">
              <Database size={13} />
              <span>Cutoff Observasi</span>
            </div>
            <div className="period-meta-val font-mono">{cutoffFormatted}</div>
          </div>

          <div className="period-meta-card">
            <div className="period-meta-label">
              <Clock size={13} />
              <span>Data Observasi DB</span>
            </div>
            <div className="period-meta-val font-mono">
              {latestObsFormatted}
            </div>
          </div>

          <div className="period-meta-card">
            <div className="period-meta-label">
              <Radio size={13} />
              <span>Kesiapan Evaluasi</span>
            </div>
            <div className="period-meta-val">
              {readinessBadge}
            </div>
          </div>
        </div>

        {/* Secondary Generator Output Shortcut (Primary CTA lives contextually in 80-Kecamatan panel) */}
        <div className="banner-action-buttons">
          <button
            type="button"
            className="btn-official-map-shortcut"
            onClick={() => onOpenOfficialMap && onOpenOfficialMap()}
            title="Buka Generator Output Peta JPG, JSON & Tabel 80 Kecamatan"
          >
            <Map size={14} />
            <span>Generator Output</span>
          </button>
        </div>
      </div>

      {/* Compact 1-Row Kesiapan Rilis Dasarian Strip (derived from existing loaded state) */}
      {Array.isArray(pipelineSteps) && pipelineSteps.length > 0 && (
        <div className="release-readiness-strip" aria-label="Kesiapan Rilis Dasarian">
          <span className="release-readiness-label">Kesiapan Rilis:</span>
          <div className="release-readiness-steps">
            {pipelineSteps.map((step, idx) => (
              <React.Fragment key={step.id}>
                <button
                  type="button"
                  className={`release-step-pill step-${step.state}`}
                  onClick={step.onClick}
                  title={step.title}
                >
                  {step.state === 'ok' ? (
                    <CheckCircle2 size={12} />
                  ) : step.state === 'warn' ? (
                    <AlertTriangle size={12} />
                  ) : (
                    <Clock size={12} />
                  )}
                  <span className="release-step-name">{step.label}</span>
                  {step.detail && <span className="release-step-detail font-mono">{step.detail}</span>}
                </button>
                {idx < pipelineSteps.length - 1 && (
                  <ChevronRight size={12} className="release-step-arrow" aria-hidden="true" />
                )}
              </React.Fragment>
            ))}
          </div>
        </div>
      )}

      {/* Slim Single-Line Collapsible Operational Warning Strip or Forecast Period Banner */}
      {isForecastPeriod ? (
        <div className="period-lagging-warning-bar bg-purple-950/80 border-purple-500/80 text-purple-200">
          <Sparkles size={15} className="text-purple-400 shrink-0" />
          <div className="lagging-warning-text">
            <strong className="text-purple-300 font-bold tracking-wide">
              Periode Prakiraan:
            </strong>{' '}
            <span>
              Dasarian ini belum berakhir; menampilkan indikator probabilitas prakiraan iklim tanpa peringatan observasi definitif.
            </span>
          </div>
        </div>
      ) : (isLagging || (readinessInfo && readinessInfo.warning_message)) && (
        <div className={`period-lagging-warning-bar warning-collapsible ${warningExpanded ? 'expanded' : 'collapsed'}`}>
          <button
            type="button"
            className="warning-collapse-trigger"
            onClick={() => setWarningExpanded((prev) => !prev)}
            aria-expanded={warningExpanded}
            title={warningExpanded ? 'Ringkas pemberitahuan' : 'Lihat detail pemberitahuan operasional'}
          >
            <AlertTriangle size={14} className="text-amber shrink-0" />
            <span className="warning-collapse-text">
              <strong>Pemberitahuan Operasional:</strong>{' '}
              {readinessInfo?.warning_message ||
                `Periode aktif (${meta?.period_label || selectedPeriodId}) melampaui data observasi terakhir (${latestObsFormatted}). Evaluasi berstatus data parsial/sementara.`}
            </span>
            <span className="warning-collapse-chevron">
              {warningExpanded ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
            </span>
          </button>
        </div>
      )}
    </div>
  );
}
