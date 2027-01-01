import React, { useMemo, useState, useEffect, useRef } from 'react';
import { MapPin, Search, Loader2, AlertCircle, Layers, Map as MapIcon } from 'lucide-react';

const EMPTY_PANEL_MESSAGE = 'Belum ada status kecamatan tersimpan untuk periode ini.';

const SHORT_MONTHS_ID = ['Jan', 'Feb', 'Mar', 'Apr', 'Mei', 'Jun', 'Jul', 'Agu', 'Sep', 'Okt', 'Nov', 'Des'];

function formatSavedWibShort(rawTimestamp) {
  const s = String(rawTimestamp || '').trim();
  const m = s.match(/^(\d{4})-(\d{2})-(\d{2})[T\s](\d{2}):(\d{2})/);
  if (!m) return s || '';
  const [, yyyy, mm, dd, hh, min] = m;
  const mon = SHORT_MONTHS_ID[parseInt(mm, 10) - 1] || mm;
  return `${dd} ${mon} ${yyyy} ${hh}:${min} WIB`;
}

function normalizeKabKey(raw) {
  const s = String(raw || '').toUpperCase().replace(/[^A-Z]/g, '');
  if (!s || s === 'ALL') return 'ALL';
  if (s.includes('ANAMBAS')) return 'ANAMBAS';
  if (s.includes('TANJUNGPINANG')) return 'TANJUNGPINANG';
  if (s.includes('BATAM')) return 'BATAM';
  if (s.includes('BINTAN')) return 'BINTAN';
  if (s.includes('KARIMUN')) return 'KARIMUN';
  if (s.includes('LINGGA')) return 'LINGGA';
  if (s.includes('NATUNA')) return 'NATUNA';
  return s;
}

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
  activeGlobalHazard = 'PDKM',
  onSelectHazard,
  selectedKecamatanId = null,
  onSelectKecamatan,
  externalKabkot = 'ALL',
  onExternalKabkotChange,
  onOpenGenerator,
}) {
  const [selectedKabkot, setSelectedKabkot] = useState('ALL');
  const [selectedCategory, setSelectedCategory] = useState('ALL');
  const [searchQuery, setSearchQuery] = useState('');
  const rowRefs = useRef({});

  // Reset local filters cleanly when period or active saved hazard changes
  useEffect(() => {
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

  // Keep panel Kabupaten/Kota filter synchronized with FilterBar selection
  useEffect(() => {
    const extKey = normalizeKabKey(externalKabkot);
    if (extKey === 'ALL') {
      setSelectedKabkot('ALL');
      return;
    }
    const matched = kabkotOptions.find((opt) => normalizeKabKey(opt.name) === extKey);
    if (matched) {
      setSelectedKabkot(matched.name);
    }
  }, [externalKabkot, kabkotOptions]);

  const handleLocalKabkotChange = (val) => {
    setSelectedKabkot(val);
    if (onExternalKabkotChange) {
      onExternalKabkotChange(val === 'ALL' ? 'ALL' : val);
    }
  };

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
      {/* Header: Keputusan Final 80 Kecamatan + Status Pill + Contextual Primary CTA */}
      <div className="priority-header kec-final-header">
        <div className="kec-final-title-col">
          <div className="flex-align gap-2 flex-wrap">
            <Layers size={17} className="text-forest shrink-0" />
            <h3 className="priority-title">Keputusan Final 80 Kecamatan</h3>
            <span
              className={`inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-bold tracking-wide border ${
                (savedSnapshot?.hazard_type || activeGlobalHazard) === 'PDCHT'
                  ? 'bg-blue-100 text-blue-800 border-blue-300'
                  : (savedSnapshot?.hazard_type || activeGlobalHazard) === 'AMAN'
                  ? 'bg-emerald-100 text-emerald-800 border-emerald-300'
                  : 'bg-amber-100 text-amber-800 border-amber-300'
              }`}
              title="Tersinkronisasi otomatis dengan pilihan bahaya aktif di bagian atas"
            >
              {savedSnapshot?.hazard_type || activeGlobalHazard}
            </span>
          </div>
          <div className="kec-final-meta-line">
            {savedSnapshot ? (
              <span className="kec-saved-pill saved-ok font-mono">
                Tersimpan {formatSavedWibShort(savedSnapshot.saved_at)}
              </span>
            ) : (
              <span className="kec-saved-pill saved-pending">
                Belum Disimpan ({periodLabel || periodId})
              </span>
            )}
          </div>
        </div>

        {onOpenGenerator && (
          <button
            type="button"
            className="btn-kec-generate-primary ds-btn-primary"
            onClick={onOpenGenerator}
            title="Tinjau rekomendasi 80 kecamatan dan buat peta/JSON/tabel resmi"
          >
            <MapIcon size={13} />
            <span>Tinjau &amp; Generate Output</span>
          </button>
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

      {/* Empty State (Period or active hazard without saved FINAL result) */}
      {!loading && !error && (!historicalData || !savedSnapshot) && (
        <div className="flex-1 flex flex-col items-center justify-center p-8 text-center">
          <div className="w-11 h-11 rounded-full bg-amber-100 text-amber-700 flex items-center justify-center mb-3">
            <MapPin size={20} />
          </div>
          <p className="text-xs font-bold text-slate-900">
            {availableHazards.length > 0 && !savedSnapshot
              ? `Belum ada keputusan final ${activeGlobalHazard} tersimpan untuk periode ini.`
              : (historicalData?.empty_panel_message || EMPTY_PANEL_MESSAGE)}
          </p>
          <p className="text-[11px] text-slate-500 mt-1">
            Periode: {periodLabel || periodId}
            {availableHazards.length > 0 && !savedSnapshot
              ? ` • Arsip tersedia: ${availableHazards.join(', ')}`
              : ''}
          </p>
        </div>
      )}

      {/* Saved FINAL Kecamatan Statuses */}
      {!loading && !error && savedSnapshot && (
        <div className="flex flex-col flex-1 min-h-0 px-3 pb-3 pt-2 gap-2">
          {/* Optional AMAN archive shortcut only when AMAN is also saved (no duplicate PDKM/PDCHT switch) */}
          {availableHazards.includes('AMAN') && onSelectHazard && (
            <div className="saved-hazard-bar flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-600">
              <span className="font-semibold text-slate-500">Arsip AMAN Tersedia:</span>
              <button
                type="button"
                onClick={() =>
                  onSelectHazard(selectedHazard === 'AMAN' ? activeGlobalHazard : 'AMAN')
                }
                className="px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-white border border-slate-300 text-slate-700 hover:bg-slate-100"
              >
                {selectedHazard === 'AMAN' ? `Kembali ke ${activeGlobalHazard}` : 'Lihat Arsip AMAN'}
              </button>
            </div>
          )}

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

          {/* Filter by 7 Kabupaten/Kota (linked to FilterBar) + Search */}
          <div className="flex items-center gap-1.5">
            <select
              aria-label="Filter Kabupaten/Kota"
              value={selectedKabkot}
              onChange={(e) => handleLocalKabkotChange(e.target.value)}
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
          <div className="saved-kec-groups flex-1 overflow-y-auto space-y-2.5 pr-1 max-h-[430px]">
            {totalFiltered === 0 ? (
              <div className="text-center text-xs text-slate-500 py-6">
                Tidak ada kecamatan yang sesuai filter saat ini.
              </div>
            ) : (
              groupedKecamatan.map((group) => (
                <div key={group.kabName} className="saved-kec-group-card rounded-lg border border-slate-200 bg-white overflow-hidden">
                  <div className="saved-kec-group-head bg-slate-100/90 px-2.5 py-1.5 text-[11px] font-extrabold text-slate-800 flex items-center justify-between border-b border-slate-200">
                    <span>{group.kabName}</span>
                    <span className="saved-kec-group-count text-[10px] font-mono text-slate-500">{group.items.length} kec.</span>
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
                              : 'bg-transparent hover:bg-slate-50'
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
