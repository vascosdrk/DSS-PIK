import React from 'react';
import {
  Sun,
  CloudRain,
  CheckCircle2,
  AlertCircle,
  AlertTriangle,
  Flame,
  HelpCircle,
  Layers,
  Check
} from 'lucide-react';

const PDCHT_RESOLUTION_OPTIONS = [
  { id: 'DASARIAN', label: 'Dasarian', title: 'Evaluasi PDCHT dari probabilitas Dasarian (>150 / >200 / >300 mm, peluang >50%). Dapat digabung dengan Bulanan.' },
  { id: 'BULANAN', label: 'Bulanan', title: 'Evaluasi PDCHT dari probabilitas Bulanan (>300 / >400 / >500 mm, peluang >50%). Dapat digabung dengan Dasarian.' },
];

export default function KpiCards({
  counts,
  pdkmCounts,
  pdchtCounts,
  activeHazardTab = 'PDKM', // 'PDKM' | 'PDCHT'
  onSelectHazardTab,
  pdchtResolutions = ['DASARIAN'], // Multi-select array: ['DASARIAN'] | ['BULANAN'] | ['DASARIAN', 'BULANAN']
  onTogglePdchtResolution,
  pdchtResolution = 'DASARIAN', // Fallback compat
  onSelectPdchtResolution,
  selectedFilter,
  onSelectFilter
}) {
  const activeResolutions = Array.isArray(pdchtResolutions) && pdchtResolutions.length > 0
    ? pdchtResolutions
    : (pdchtResolution === 'DASARIAN+BULANAN' ? ['DASARIAN', 'BULANAN'] : [pdchtResolution || 'DASARIAN']);

  const handleToggleResolution = (optId) => {
    if (onTogglePdchtResolution) {
      onTogglePdchtResolution(optId);
      return;
    }
    if (onSelectPdchtResolution) {
      const exists = activeResolutions.includes(optId);
      if (exists && activeResolutions.length === 1) return; // Minimal 1 resolusi harus aktif
      const next = exists
        ? activeResolutions.filter((r) => r !== optId)
        : [...activeResolutions, optId];
      const nextMode = next.includes('DASARIAN') && next.includes('BULANAN')
        ? 'DASARIAN+BULANAN'
        : next[0];
      onSelectPdchtResolution(nextMode);
    }
  };

  // Defensive fallbacks
  const pdkm = pdkmCounts || { total: 57, AMAN: 0, WASPADA: 0, SIAGA: 0, AWAS: 0, INSUFFICIENT: 0 };
  const pdcht = pdchtCounts || { total: 57, AMAN: 0, WASPADA: 0, SIAGA: 0, AWAS: 0, INSUFFICIENT: 0 };
  const activeCounts = activeHazardTab === 'PDCHT' ? pdcht : pdkm;

  const pdkmAlerts = (pdkm.WASPADA || 0) + (pdkm.SIAGA || 0) + (pdkm.AWAS || 0);
  const pdchtAlerts = (pdcht.WASPADA || 0) + (pdcht.SIAGA || 0) + (pdcht.AWAS || 0);

  const cards = [
    {
      id: 'ALL',
      title: 'Total Stasiun',
      count: activeCounts.total || 57,
      icon: Layers,
      colorClass: 'kpi-total',
      description: 'Seluruh pos pengamatan Kepri',
      isAlertMetric: false,
    },
    {
      id: 'AMAN',
      title: 'Aman / Normal',
      count: (activeCounts.AMAN || activeCounts.NORMAL || 0),
      icon: CheckCircle2,
      colorClass: 'kpi-normal',
      description: activeHazardTab === 'PDKM' ? 'Indikator kekeringan aman' : 'Peluang CH tinggi aman',
      isAlertMetric: false,
    },
    {
      id: 'WASPADA',
      title: 'Waspada',
      count: activeCounts.WASPADA || 0,
      icon: AlertCircle,
      colorClass: 'kpi-waspada',
      description: activeHazardTab === 'PDKM' ? 'Indikasi awal kekeringan' : 'Peluang CH tinggi (>50%)',
      isAlertMetric: true,
    },
    {
      id: 'SIAGA',
      title: 'Siaga',
      count: activeCounts.SIAGA || 0,
      icon: AlertTriangle,
      colorClass: 'kpi-siaga',
      description: activeHazardTab === 'PDKM' ? 'Kekeringan signifikan' : 'Peluang CH lebat (>50%)',
      isAlertMetric: true,
    },
    {
      id: 'AWAS',
      title: 'Awas',
      count: activeCounts.AWAS || 0,
      icon: Flame,
      colorClass: 'kpi-awas',
      description: activeHazardTab === 'PDKM' ? 'Kekeringan ekstrem' : 'Peluang CH ekstrem (>50%)',
      isAlertMetric: true,
    },
    {
      id: 'INSUFFICIENT',
      title: 'Data Tidak Cukup',
      count: (activeCounts.INSUFFICIENT || activeCounts.INCOMPLETE || 0),
      icon: HelpCircle,
      colorClass: 'kpi-incomplete',
      description: 'Parameter belum lengkap',
      isAlertMetric: false,
    },
  ];

  return (
    <div className="dual-hazard-kpi-container mb-3">
      {/* 1. Hazard Summary Header & Global Synced Segmented Mode Switcher */}
      <div className="hazard-summary-bar ds-card flex flex-wrap items-center justify-between gap-3 mb-2 bg-white px-3.5 py-2 rounded-lg border border-slate-200">
        <div className="flex items-center space-x-2">
          <span className="hazard-summary-heading text-xs font-semibold text-slate-700 tracking-wide">
            Evaluasi 57 Pos Hujan
          </span>
          <span className="hazard-scope-pill text-[11px] font-medium text-slate-500">
            Indikator Observasi &amp; Model
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="hazard-mode-segmented ds-segmented inline-flex items-center gap-1.5" role="tablist" aria-label="Mode Bahaya">
            <button
              type="button"
              role="tab"
              aria-selected={activeHazardTab === 'PDKM'}
              className={`hazard-tab-btn hazard-tab-pdkm ds-segmented-btn flex items-center space-x-1.5 px-3 py-1.5 rounded-md text-xs font-semibold border transition-colors ${
                activeHazardTab === 'PDKM'
                  ? 'active bg-[#b45309] border-[#b45309] text-white'
                  : 'bg-white border-[#fed7aa] text-slate-700 hover:bg-[#fffbeb] hover:border-[#f59e0b] hover:text-[#92400e]'
              }`}
              onClick={() => onSelectHazardTab && onSelectHazardTab('PDKM')}
              title="Tampilkan statistik Peringatan Dini Kekeringan Meteorologis"
            >
              <Sun size={14} className={activeHazardTab === 'PDKM' ? 'hazard-tab-icon text-white' : 'hazard-tab-icon text-[#b45309]'} />
              <span>PDKM (Kekeringan)</span>
              <span
                className={`hazard-tab-count ml-1 px-1.5 py-0.2 rounded font-mono text-[11px] ${
                  activeHazardTab === 'PDKM'
                    ? 'bg-white/20 text-white'
                    : 'bg-amber-50 text-[#92400e] border border-amber-200/80'
                }`}
              >
                {pdkmAlerts}
              </span>
            </button>

            <button
              type="button"
              role="tab"
              aria-selected={activeHazardTab === 'PDCHT'}
              className={`hazard-tab-btn hazard-tab-pdcht ds-segmented-btn flex items-center space-x-1.5 px-3 py-1.5 rounded-md text-xs font-semibold border transition-colors ${
                activeHazardTab === 'PDCHT'
                  ? 'active bg-[#1d4ed8] border-[#1d4ed8] text-white'
                  : 'bg-white border-[#bfdbfe] text-slate-700 hover:bg-[#eff6ff] hover:border-[#60a5fa] hover:text-[#1e40af]'
              }`}
              onClick={() => onSelectHazardTab && onSelectHazardTab('PDCHT')}
              title="Tampilkan statistik Peringatan Dini Curah Hujan Tinggi"
            >
              <CloudRain size={14} className={activeHazardTab === 'PDCHT' ? 'hazard-tab-icon text-white' : 'hazard-tab-icon text-[#1d4ed8]'} />
              <span>PDCHT (Hujan Tinggi)</span>
              <span
                className={`hazard-tab-count ml-1 px-1.5 py-0.2 rounded font-mono text-[11px] ${
                  activeHazardTab === 'PDCHT'
                    ? 'bg-white/20 text-white'
                    : 'bg-blue-50 text-[#1e40af] border border-blue-200/80'
                }`}
              >
                {pdchtAlerts}
              </span>
            </button>
          </div>

          {activeHazardTab === 'PDCHT' && (
            <div
              className="pdcht-resolution-group inline-flex items-center gap-1 rounded-md border border-slate-200 bg-slate-50 px-1 py-0.5"
              role="group"
              aria-label="Resolusi Evaluasi PDCHT (Multi-Select)"
            >
              {PDCHT_RESOLUTION_OPTIONS.map((opt) => {
                const isSelected = activeResolutions.includes(opt.id);
                const isOnlyActive = isSelected && activeResolutions.length === 1;
                return (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => handleToggleResolution(opt.id)}
                    aria-pressed={isSelected}
                    title={
                      isOnlyActive
                        ? `${opt.title} (Minimal satu resolusi harus tetap aktif)`
                        : opt.title
                    }
                    className={`pdcht-res-pill inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[5px] text-[11px] font-semibold transition-colors ${
                      isSelected
                        ? 'active bg-white text-slate-900 border border-slate-300'
                        : 'text-slate-500 hover:text-slate-900 border border-transparent'
                    }`}
                  >
                    <span
                      className={`pdcht-res-check inline-flex items-center justify-center w-3.5 h-3.5 rounded-[3px] border text-[9px] ${
                        isSelected
                          ? 'bg-[#1d4ed8] border-[#1d4ed8] text-white'
                          : 'border-slate-300 bg-white text-transparent'
                      }`}
                    >
                      <Check size={10} strokeWidth={3} />
                    </span>
                    <span>{opt.label}</span>
                  </button>
                );
              })}
            </div>
          )}
        </div>
      </div>

      {/* 2. Flat Institutional KPI Summary Cards Grid */}
      <div className="kpi-grid">
        {cards.map((card) => {
          const IconComponent = card.icon;
          const isActive = selectedFilter === card.id;
          const hasPositiveAlert = card.isAlertMetric && card.count > 0;
          return (
            <div
              key={card.id}
              className={`kpi-card ${card.colorClass} ${isActive ? 'active' : ''} ${hasPositiveAlert ? 'has-alert-value' : ''}`}
              onClick={() => onSelectFilter(card.id)}
              role="button"
              tabIndex={0}
              title={`Filter stasiun dengan status ${card.title} pada mode ${activeHazardTab}`}
            >
              <div className="kpi-card-header">
                <span className="kpi-card-title">{card.title}</span>
                <div className="kpi-icon-wrapper">
                  <IconComponent size={16} />
                </div>
              </div>

              <div className="kpi-card-body">
                <span className="kpi-count font-mono">{card.count}</span>
              </div>

              <div className="kpi-card-footer">
                <span className="kpi-desc">{card.description}</span>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
