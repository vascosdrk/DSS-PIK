import React, { useMemo, useState, useEffect, useRef } from 'react';
import { MapPin, Search, Loader2, AlertCircle, Layers, ShieldCheck } from 'lucide-react';

const EMPTY_PANEL_MESSAGE = 'Belum ada status kecamatan tersimpan untuk periode ini.';

const STATUS_META = {
  AWAS: { label: 'Awas', dot: '#FF0000', badgeBg: 'bg-red-100 text-red-900 border-red-300' },
  SIAGA: { label: 'Siaga', dot: '#E69138', badgeBg: 'bg-orange-100 text-orange-900 border-orange-300' },
  WASPADA: { label: 'Waspada', dot: '#FFFF00', badgeBg: 'bg-yellow-100 text-yellow-900 border-yellow-300' },
  AMAN: { label: 'Aman', dot: '#33FF00', badgeBg: 'bg-emerald-100 text-emerald-900 border-emerald-300' },
  INSUFFICIENT_DATA: { label: 'Data Tidak Cukup', dot: '#94A3B8', badgeBg: 'bg-slate-100 text-slate-700 border-slate-300' },
};

export default function SavedKecamatanStatusPanel({
  periodId,
  periodLabel,
  loading = false,
  error = null,
  historicalData = null,
  selectedHazard = null,
  onSelectHazard,
  selectedKecamatanId = null,
  onSelectKecamatan,
}) {
  const [selectedKabkot, setSelectedKabkot] = useState('ALL');
  const [selectedCategory, setSelectedCategory] = useState('ALL');
  const [searchQuery, setSearchQuery] = useState('');
  const rowRefs = useRef({});

  // Reset local filters cleanly when period or active saved hazard changes
  useEffect(() => {
    setSelectedKabkot('ALL');
    setSelectedCategory('ALL');
    setSearchQuery('');
  }, [periodId, selectedHazard]);

  // Auto-scroll highlighted kecamatan row into view when user clicks a polygon on the left map
  useEffect(() => {
    if (!selectedKecamatanId) return;
    const el = rowRefs.current[selectedKecamatanId];
    if (el && typeof el.scrollIntoView === 'function') {
      el.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
  }, [selectedKecamatanId]);

  const availableHazards = historicalData?.available_hazards || [];
  const activeMapEntry = selectedHazard ? historicalData?.maps?.[selectedHazard] : null;
  const savedSnapshot = activeMapEntry?.snapshot || null;

  // Strictly derive list from the EXACT SAME saved FINAL snapshot (ZERO recalculation)
  const allKecamatan = useMemo(() => {
    if (!activeMapEntry) return [];
    if (Array.isArray(activeMapEntry.kecamatan_statuses) && activeMapEntry.kecamatan_statuses.length > 0) {
      return activeMapEntry.kecamatan_statuses;
    }
    const feats = activeMapEntry.geojson?.features || [];
    return feats.map((f) => {
      const p = f.properties || {};
      return {
        kecamatan_id: p.kecamatan_id || '',
        kdcpum: p.kdcpum || '',
        kecamatan_name: p.kecamatan_name || p.kecamatan_id || '',
        kabkot: p.kabkot || '',
        region_name: p.region_name || p.kabkot || '',
        warning_level: String(p.warning_level || 'INSUFFICIENT_DATA').toUpperCase(),
        fillColor: p.fillColor || '#94A3B8',
        override_reason: p.override_reason || '',
      };
    });
  }, [activeMapEntry]);

  // Category counts across all 80 official kecamatan
  const counts = useMemo(() => {
    const c = { AWAS: 0, SIAGA: 0, WASPADA: 0, AMAN: 0, INSUFFICIENT_DATA: 0 };
    allKecamatan.forEach((k) => {
      const lvl = STATUS_META[k.warning_level] ? k.warning_level : 'INSUFFICIENT_DATA';
      c[lvl] += 1;
    });
    return c;
  }, [allKecamatan]);

  // 7 official Kabupaten/Kota list derived from the 80-kecamatan snapshot
  const kabkotOptions = useMemo(() => {
    const byKab = {};
    allKecamatan.forEach((k) => {
      const key = k.region_name || k.kabkot || 'Lainnya';
      byKab[key] = (byKab[key] || 0) + 1;
    });
    return Object.keys(byKab)
      .sort()
      .map((name) => ({ name, count: byKab[name] }));
  }, [allKecamatan]);

  // Filtered & grouped kecamatan
  const groupedKecamatan = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const filtered = allKecamatan.filter((k) => {
      const groupName = k.region_name || k.kabkot || 'Lainnya';
      if (selectedKabkot !== 'ALL' && groupName !== selectedKabkot) return false;
      const lvl = STATUS_META[k.warning_level] ? k.warning_level : 'INSUFFICIENT_DATA';
      if (selectedCategory !== 'ALL' && lvl !== selectedCategory) return false;
      if (q) {
        const matchName = (k.kecamatan_name || '').toLowerCase().includes(q);
        const matchKab = groupName.toLowerCase().includes(q);
        const matchCode = (k.kdcpum || '').toLowerCase().includes(q);
        if (!matchName && !matchKab && !matchCode) return false;
      }
      return true;
    });

    const groups = {};
    filtered.forEach((k) => {
      const groupName = k.region_name || k.kabkot || 'Lainnya';
      if (!groups[groupName]) groups[groupName] = [];
      groups[groupName].push(k);
    });

    return Object.keys(groups)
      .sort()
      .map((kabName) => ({
        kabName,
        items: groups[kabName].sort((a, b) =>
          (a.kecamatan_name || '').localeCompare(b.kecamatan_name || '')
        ),
      }));
  }, [allKecamatan, selectedKabkot, selectedCategory, searchQuery]);

  const totalFiltered = useMemo(
    () => groupedKecamatan.reduce((acc, g) => acc + g.items.length, 0),
    [groupedKecamatan]
  );

  return (
    <div className="priority-overview-panel flex flex-col h-full">
      {/* Header */}
      <div className="priority-header">
        <div className="flex-align gap-2">
          <Layers size={18} className="text-forest" />
          <h3 className="priority-title">Daftar Status Kecamatan</h3>
        </div>
        {savedSnapshot ? (
          <span
            className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-[11px] font-extrabold tracking-wide border ${
              savedSnapshot.hazard_type === 'PDCHT'
                ? 'bg-blue-100 text-blue-800 border-blue-300'
                : savedSnapshot.hazard_type === 'AMAN'
                ? 'bg-emerald-100 text-emerald-800 border-emerald-300'
                : 'bg-amber-100 text-amber-800 border-amber-300'
            }`}
          >
            {savedSnapshot.hazard_type}
          </span>
        ) : (
          <span className="priority-count-badge">
            {periodLabel || periodId}
          </span>
        )}
      </div>

      {/* Loading State */}
      {loading && (
        <div className="flex-1 flex flex-col items-center justify-center p-8 text-slate-600 text-xs gap-2">
          <Loader2 size={20} className="spin text-emerald-700" />
          <span>Memuat status kecamatan tersimpan...</span>
        </div>
      )}

      {/* Error State */}
      {!loading && error && (
        <div className="p-4">
          <div className="rounded-lg border border-rose-300 bg-rose-50 text-rose-900 p-3 text-xs flex items-center gap-2">
            <AlertCircle size={16} className="shrink-0 text-rose-600" />
            <span>{error}</span>
          </div>
        </div>
      )}

      {/* Empty State (Period without saved FINAL result — NEVER show live stations or live DSS) */}
      {!loading && !error && (!historicalData || availableHazards.length === 0) && (
        <div className="flex-1 flex flex-col items-center justify-center p-8 text-center">
          <div className="w-11 h-11 rounded-full bg-amber-100 text-amber-700 flex items-center justify-center mb-3">
            <MapPin size={20} />
          </div>
          <p className="text-xs font-bold text-slate-900">
            {historicalData?.empty_panel_message || EMPTY_PANEL_MESSAGE}
          </p>
          <p className="text-[11px] text-slate-500 mt-1">
            Periode: {periodLabel || periodId}
          </p>
        </div>
      )}

      {/* Saved FINAL Kecamatan Statuses */}
      {!loading && !error && savedSnapshot && (
        <div className="flex flex-col flex-1 min-h-0 px-3 pb-3 pt-2 gap-2">
          {/* Metadata strip + hazard switcher (if both PDKM & PDCHT saved) */}
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-slate-50 border border-slate-200 px-2.5 py-1.5 text-[11px] text-slate-600">
            <div className="flex items-center gap-1.5">
              <ShieldCheck size={13} className="text-emerald-700 shrink-0" />
              <span>
                Disimpan oleh <strong>{savedSnapshot.saved_by}</strong> &bull;{' '}
                <span className="font-mono">{savedSnapshot.saved_at} WIB</span>
              </span>
            </div>
            {availableHazards.length > 1 && onSelectHazard && (
              <div className="inline-flex items-center gap-1">
                {availableHazards.map((hz) => (
                  <button
                    key={hz}
                    type="button"
                    onClick={() => onSelectHazard(hz)}
                    className={`px-2 py-0.5 rounded text-[10px] font-bold transition ${
                      selectedHazard === hz
                        ? hz === 'PDCHT'
                          ? 'bg-blue-600 text-white'
                          : hz === 'AMAN'
                          ? 'bg-emerald-600 text-white'
                          : 'bg-amber-600 text-white'
                        : 'bg-white border border-slate-300 text-slate-700 hover:bg-slate-100'
                    }`}
                  >
                    {hz}
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* Compact Category Summary Strip (clickable filter chips) */}
          <div className="flex flex-wrap items-center gap-1 text-[10px]">
            <button
              type="button"
              onClick={() => setSelectedCategory('ALL')}
              className={`px-2 py-0.5 rounded-full border font-bold transition ${
                selectedCategory === 'ALL'
                  ? 'bg-slate-800 text-white border-slate-800'
                  : 'bg-white text-slate-700 border-slate-300 hover:bg-slate-50'
              }`}
            >
              Semua ({allKecamatan.length})
            </button>
            {(['AWAS', 'SIAGA', 'WASPADA', 'AMAN', 'INSUFFICIENT_DATA']).map((catKey) => {
              const m = STATUS_META[catKey];
              const isAct = selectedCategory === catKey;
              return (
                <button
                  key={catKey}
                  type="button"
                  onClick={() => setSelectedCategory(isAct ? 'ALL' : catKey)}
                  className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full border font-bold transition ${
                    isAct
                      ? 'bg-slate-800 text-white border-slate-800'
                      : 'bg-white text-slate-700 border-slate-300 hover:bg-slate-50'
                  }`}
                >
                  <span
                    className="w-2 h-2 rounded-full shrink-0"
                    style={{ backgroundColor: m.dot, border: catKey === 'WASPADA' ? '1px solid #cbd5e1' : 'none' }}
                  />
                  <span>{m.label} ({counts[catKey]})</span>
                </button>
              );
            })}
          </div>

          {/* Filter by 7 Kabupaten/Kota + Search */}
          <div className="flex items-center gap-1.5">
            <select
              aria-label="Filter Kabupaten/Kota"
              value={selectedKabkot}
              onChange={(e) => setSelectedKabkot(e.target.value)}
              className="rounded-md border border-slate-300 bg-white px-2 py-1 text-[11px] font-semibold text-slate-700 max-w-[195px]"
            >
              <option value="ALL">Semua Kab/Kota ({allKecamatan.length})</option>
              {kabkotOptions.map((kab) => (
                <option key={kab.name} value={kab.name}>
                  {kab.name} ({kab.count})
                </option>
              ))}
            </select>

            <div className="relative flex-1">
              <Search size={12} className="absolute left-2 top-1/2 -translate-y-1/2 text-slate-400" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Cari kecamatan..."
                className="w-full rounded-md border border-slate-300 bg-white pl-6 pr-2 py-1 text-[11px] text-slate-800"
              />
            </div>
          </div>

          {/* Grouped Kecamatan List */}
          <div className="flex-1 overflow-y-auto space-y-2.5 pr-1 max-h-[430px]">
            {totalFiltered === 0 ? (
              <div className="text-center text-xs text-slate-500 py-6">
                Tidak ada kecamatan yang sesuai filter saat ini.
              </div>
            ) : (
              groupedKecamatan.map((group) => (
                <div key={group.kabName} className="rounded-lg border border-slate-200 bg-white overflow-hidden">
                  <div className="bg-slate-100/90 px-2.5 py-1.5 text-[11px] font-extrabold text-slate-800 flex items-center justify-between border-b border-slate-200">
                    <span>{group.kabName}</span>
                    <span className="text-[10px] font-mono text-slate-500">{group.items.length} kec.</span>
                  </div>
                  <div className="divide-y divide-slate-100">
                    {group.items.map((kec) => {
                      const lvl = STATUS_META[kec.warning_level] ? kec.warning_level : 'INSUFFICIENT_DATA';
                      const meta = STATUS_META[lvl];
                      const isSelected = selectedKecamatanId && selectedKecamatanId === kec.kecamatan_id;
                      return (
                        <button
                          key={kec.kecamatan_id}
                          ref={(el) => {
                            if (el) rowRefs.current[kec.kecamatan_id] = el;
                          }}
                          type="button"
                          onClick={() => onSelectKecamatan && onSelectKecamatan(kec)}
                          className={`w-full text-left px-2.5 py-1.5 flex items-center justify-between gap-2 text-xs transition ${
                            isSelected
                              ? 'bg-emerald-50 ring-2 ring-inset ring-emerald-500'
                              : 'hover:bg-slate-50'
                          }`}
                        >
                          <div className="min-w-0">
                            <div className="flex items-center gap-1.5">
                              <span
                                className="w-2.5 h-2.5 rounded-full shrink-0"
                                style={{
                                  backgroundColor: kec.fillColor || meta.dot,
                                  border: lvl === 'WASPADA' ? '1px solid #94a3b8' : 'none',
                                }}
                              />
                              <span className="font-semibold text-slate-800 truncate">
                                Kecamatan {kec.kecamatan_name}
                              </span>
                            </div>
                            {kec.override_reason && (
                              <div className="text-[10px] text-slate-500 pl-4 truncate">
                                Catatan: {kec.override_reason}
                              </div>
                            )}
                          </div>
                          <span className={`px-2 py-0.5 rounded-full border text-[10px] font-bold shrink-0 ${meta.badgeBg}`}>
                            {meta.label}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      )}
    </div>
  );
}
