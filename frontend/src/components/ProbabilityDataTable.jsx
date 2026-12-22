import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  Search,
  RotateCcw,
  AlertCircle,
  Percent,
  UploadCloud,
  ShieldAlert,
  Edit3,
  Check,
  X,
  Sliders,
} from 'lucide-react';
import { API_ENDPOINTS, authFetch } from '../config';
import './ProbabilityDataTable.css';

export default function ProbabilityDataTable({
  onOpenDownload,
  activePeriodId = '2026-10-das3',
  onOpenIngestion,
  onOpenManagement,
  externalResolutionMode = null,
  onResolutionChange = null,
  embeddedMode = false,
}) {
  // Resolution Switch: DASARIAN vs BULANAN
  const [resolutionMode, setResolutionMode] = useState(
    externalResolutionMode || (activePeriodId && !activePeriodId.includes('das') ? 'BULANAN' : 'DASARIAN')
  );

  const [selectedPeriodId, setSelectedPeriodId] = useState(activePeriodId);
  const [selectedIssueDate, setSelectedIssueDate] = useState('');
  const [vintageCatalogByRes, setVintageCatalogByRes] = useState({ DASARIAN: [], BULANAN: [] });
  const [probPeriodsData, setProbPeriodsData] = useState({ dasarian: [], bulanan: [] });
  const [probRows, setProbRows] = useState([]);
  const [meta, setMeta] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  // Filters State
  const [searchQuery, setSearchQuery] = useState('');
  const [kabupatenFilter, setKabupatenFilter] = useState('ALL');

  // Inline Adjustment State (Sprint 2.14)
  const [editMode, setEditMode] = useState(false);
  const [editingRow, setEditingRow] = useState(null);
  const [editBn, setEditBn] = useState('33.3');
  const [editN, setEditN] = useState('33.4');
  const [editAn, setEditAn] = useState('33.3');
  const [editNote, setEditNote] = useState('');
  const [savingAdjust, setSavingAdjust] = useState(false);
  const [adjustError, setAdjustError] = useState('');
  const [adjustBanner, setAdjustBanner] = useState('');

  const activeVintageCatalog = useMemo(
    () => (resolutionMode === 'BULANAN' ? vintageCatalogByRes.BULANAN : vintageCatalogByRes.DASARIAN) || [],
    [resolutionMode, vintageCatalogByRes]
  );

  const activeVintageObj = useMemo(() => {
    if (!activeVintageCatalog.length) return null;
    return activeVintageCatalog.find((v) => v.issue_date === selectedIssueDate) || activeVintageCatalog[0];
  }, [activeVintageCatalog, selectedIssueDate]);

  const dependentPeriodsList = useMemo(() => {
    if (activeVintageObj && Array.isArray(activeVintageObj.target_periods) && activeVintageObj.target_periods.length > 0) {
      return activeVintageObj.target_periods;
    }
    return resolutionMode === 'BULANAN' ? (probPeriodsData.bulanan || []) : (probPeriodsData.dasarian || []);
  }, [activeVintageObj, resolutionMode, probPeriodsData]);

  // Helper to hydrate cascading Vintage -> Target Period cleanly for a resolution
  const applyResolutionSelection = useCallback((resMode, catalogData, periodsData, preferredPeriodId = '') => {
    const cat = (resMode === 'BULANAN' ? catalogData?.BULANAN : catalogData?.DASARIAN) || [];
    if (cat.length > 0) {
      let chosenVintage = cat[0];
      if (preferredPeriodId) {
        const matchV = cat.find((v) => (v.target_periods || []).some((tp) => tp.period_id === preferredPeriodId));
        if (matchV) chosenVintage = matchV;
      }
      const tps = chosenVintage.target_periods || [];
      const chosenPid =
        preferredPeriodId && tps.some((tp) => tp.period_id === preferredPeriodId)
          ? preferredPeriodId
          : (tps[0]?.period_id || '');
      setSelectedIssueDate(chosenVintage.issue_date);
      setSelectedPeriodId(chosenPid);
      return;
    }
    const fallbackList = resMode === 'BULANAN' ? (periodsData?.bulanan || []) : (periodsData?.dasarian || []);
    setSelectedIssueDate('');
    setSelectedPeriodId(fallbackList[0]?.period_id || '');
  }, []);

  // Load available periods + cascading vintage catalog once (and on resolution refresh)
  const fetchAvailablePeriods = useCallback(() => {
    authFetch(API_ENDPOINTS.PROBABILITY_PERIODS)
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json();
      })
      .then((data) => {
        if (data && (data.dasarian || data.bulanan || data.vintage_catalog)) {
          const pData = { dasarian: data.dasarian || [], bulanan: data.bulanan || [] };
          const vCat = {
            DASARIAN: data.vintage_catalog?.DASARIAN || [],
            BULANAN: data.vintage_catalog?.BULANAN || [],
          };
          setProbPeriodsData(pData);
          setVintageCatalogByRes(vCat);
          applyResolutionSelection(resolutionMode, vCat, pData, selectedPeriodId);
        }
      })
      .catch((err) => {
        console.warn('Fallback to standard PERIODS endpoint:', err);
        authFetch(API_ENDPOINTS.PERIODS)
          .then((res) => res.json())
          .then((data) => {
            if (data && Array.isArray(data.periods)) {
              setProbPeriodsData({ dasarian: data.periods, bulanan: [] });
            }
          })
          .catch((e) => console.error('Failed to load fallback periods:', e));
      });
  }, [resolutionMode, applyResolutionSelection]);

  useEffect(() => {
    fetchAvailablePeriods();
  }, [fetchAvailablePeriods]);

  // Handle Switch Resolution
  const handleSwitchResolution = (newRes) => {
    if (newRes !== resolutionMode) {
      setResolutionMode(newRes);
      if (onResolutionChange) {
        onResolutionChange(newRes);
      }
      applyResolutionSelection(newRes, vintageCatalogByRes, probPeriodsData);
    }
  };

  // Handle Primary Vintage Selection -> strictly cascade dependent Periode Target
  const handleSelectVintage = (newIssueDate) => {
    setSelectedIssueDate(newIssueDate);
    const vObj = activeVintageCatalog.find((v) => v.issue_date === newIssueDate);
    const tps = vObj?.target_periods || [];
    if (tps.length > 0 && !tps.some((tp) => tp.period_id === selectedPeriodId)) {
      setSelectedPeriodId(tps[0].period_id);
    }
  };

  // Sync with externalResolutionMode from 2-level Resolusi Prakiraan filter
  useEffect(() => {
    if (externalResolutionMode && externalResolutionMode !== resolutionMode) {
      setResolutionMode(externalResolutionMode);
      applyResolutionSelection(externalResolutionMode, vintageCatalogByRes, probPeriodsData);
      setKabupatenFilter('ALL');
      setSearchQuery('');
    }
  }, [externalResolutionMode, resolutionMode, vintageCatalogByRes, probPeriodsData, applyResolutionSelection]);

  // Sync with activePeriodId prop if changed from parent
  useEffect(() => {
    if (activePeriodId) {
      const nextRes = activePeriodId.includes('das') ? 'DASARIAN' : 'BULANAN';
      setResolutionMode(nextRes);
      applyResolutionSelection(nextRes, vintageCatalogByRes, probPeriodsData, activePeriodId);
    }
  }, [activePeriodId]);

  // Fetch Probability Data (strictly bound to selectedPeriodId + selectedIssueDate)
  const fetchProbabilityData = useCallback(() => {
    if (!selectedPeriodId) {
      setProbRows([]);
      setMeta(null);
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);

    const params = {
      period_id: selectedPeriodId,
      page_size: 100, // 57 stations in Kepri
    };
    if (selectedIssueDate) {
      params.issue_date = selectedIssueDate;
    }

    const url = API_ENDPOINTS.PROBABILITY_DATA(params);

    authFetch(url)
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}: Gagal memuat data probabilitas`);
        return res.json();
      })
      .then((data) => {
        setProbRows(data.data || []);
        setMeta(data.meta || null);
        if (!selectedIssueDate && data.meta?.active_vintage_issue) {
          setSelectedIssueDate(data.meta.active_vintage_issue);
        }
      })
      .catch((err) => {
        console.error('Failed to fetch probability data:', err);
        setError('Gagal memuat dataset probabilitas prakiraan dari server.');
      })
      .finally(() => {
        setLoading(false);
      });
  }, [selectedPeriodId, selectedIssueDate]);

  useEffect(() => {
    fetchProbabilityData();
  }, [fetchProbabilityData]);

  // Unique Kabupatens for dropdown
  const kabupatenList = useMemo(() => {
    const set = new Set();
    probRows.forEach((r) => {
      if (r.kabupaten) set.add(r.kabupaten);
    });
    return Array.from(set).sort();
  }, [probRows]);

  // Filtered rows based on search and kabupaten, sorted strictly by kabupaten then station_name
  const filteredRows = useMemo(() => {
    const list = probRows.filter((r) => {
      if (kabupatenFilter !== 'ALL' && r.kabupaten !== kabupatenFilter) {
        return false;
      }
      if (searchQuery.trim()) {
        const q = searchQuery.toLowerCase().trim();
        const matchName = (r.station_name || '').toLowerCase().includes(q);
        const matchId = (r.station_id || '').toLowerCase().includes(q);
        const matchKab = (r.kabupaten || '').toLowerCase().includes(q);
        if (!matchName && !matchId && !matchKab) return false;
      }
      return true;
    });

    // Preserve canonical 57-station CH order returned by backend (Stamet RHF -> ... -> 5 ARG)
    return list;
  }, [probRows, kabupatenFilter, searchQuery]);

  const resolution = meta?.resolution || resolutionMode;
  const activeIssue = selectedIssueDate || meta?.active_vintage_issue || '';
  const isLatestVintage =
    activeVintageCatalog.length > 0
      ? activeIssue === activeVintageCatalog[0].issue_date
      : true;
  const adjustedOverridesCount = useMemo(
    () => probRows.filter((r) => Boolean(r.is_adjusted)).length,
    [probRows]
  );

  const parsedProbSum = useMemo(() => {
    const b = Number(String(editBn).replace(',', '.'));
    const n = Number(String(editN).replace(',', '.'));
    const a = Number(String(editAn).replace(',', '.'));
    if (!Number.isFinite(b) || !Number.isFinite(n) || !Number.isFinite(a)) return null;
    return Math.round((b + n + a) * 100) / 100;
  }, [editBn, editN, editAn]);

  const isProbSumValid = parsedProbSum !== null && Math.abs(parsedProbSum - 100.0) <= 0.1;

  const openProbEditor = (row) => {
    if (!editMode) return;
    setEditingRow(row);
    const hasTerciles = row.prob_bn !== null && row.prob_bn !== undefined;
    setEditBn(hasTerciles ? String(row.prob_bn) : '33.3');
    setEditN(hasTerciles ? String(row.prob_n) : '33.4');
    setEditAn(hasTerciles ? String(row.prob_an) : '33.3');
    setEditNote(row.adjustment_note || '');
    setAdjustError('');
  };

  const closeProbEditor = () => {
    setEditingRow(null);
    setAdjustError('');
  };

  const handleNormalizeTo100 = () => {
    const b = Math.max(0, Number(String(editBn).replace(',', '.')) || 0);
    const n = Math.max(0, Number(String(editN).replace(',', '.')) || 0);
    const a = Math.max(0, Number(String(editAn).replace(',', '.')) || 0);
    const total = b + n + a;
    if (total <= 0) {
      setEditBn('33.3');
      setEditN('33.4');
      setEditAn('33.3');
      return;
    }
    const nb = Math.round((b / total) * 1000) / 10;
    const nn = Math.round((n / total) * 1000) / 10;
    const na = Math.round((100 - nb - nn) * 10) / 10;
    setEditBn(String(nb));
    setEditN(String(nn));
    setEditAn(String(Math.max(0, na)));
  };

  const handleSaveProbAdjustment = async (e) => {
    e.preventDefault();
    if (!editingRow) return;
    const b = Number(String(editBn).replace(',', '.'));
    const n = Number(String(editN).replace(',', '.'));
    const a = Number(String(editAn).replace(',', '.'));
    if (!Number.isFinite(b) || !Number.isFinite(n) || !Number.isFinite(a)) {
      setAdjustError('Nilai BN, N, dan AN harus berupa angka 0–100%.');
      return;
    }
    if (Math.abs(b + n + a - 100.0) > 0.1) {
      setAdjustError('Total BN + N + AN harus 100% (±0,1%). Gunakan tombol "Normalisasi ke 100%".');
      return;
    }
    setSavingAdjust(true);
    setAdjustError('');
    try {
      const res = await authFetch(API_ENDPOINTS.FORECAST_ADJUST_PROBABILITY, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          items: [
            {
              resolution,
              target_period: selectedPeriodId,
              vintage: activeIssue || (editingRow.forecast_issue !== 'TIDAK_TERSEDIA' ? editingRow.forecast_issue : ''),
              station_id: editingRow.station_id,
              bn: b,
              n,
              an: a,
              note: editNote.trim() || null,
            },
          ],
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `Gagal menyimpan penyesuaian probabilitas (HTTP ${res.status})`);
      }
      setAdjustBanner(`Penyesuaian probabilitas ${editingRow.station_name} berhasil disimpan.`);
      setEditingRow(null);
      fetchProbabilityData();
    } catch (err) {
      setAdjustError(err.message || 'Gagal menyimpan penyesuaian probabilitas.');
    } finally {
      setSavingAdjust(false);
    }
  };

  const handleResetProbAdjustment = async () => {
    if (!editingRow) return;
    setSavingAdjust(true);
    setAdjustError('');
    try {
      const url = API_ENDPOINTS.FORECAST_ADJUST_RESET('probability', {
        resolution,
        target_period: selectedPeriodId,
        vintage: activeIssue || (editingRow.forecast_issue !== 'TIDAK_TERSEDIA' ? editingRow.forecast_issue : ''),
        station_id: editingRow.station_id,
      });
      const res = await authFetch(url, { method: 'DELETE' });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `Gagal mengembalikan ke nilai asli (HTTP ${res.status})`);
      }
      setAdjustBanner(`Nilai probabilitas ${editingRow.station_name} dikembalikan ke nilai asli model.`);
      setEditingRow(null);
      fetchProbabilityData();
    } catch (err) {
      setAdjustError(err.message || 'Gagal mereset nilai penyesuaian.');
    } finally {
      setSavingAdjust(false);
    }
  };

  // Format probability strictly in 0-100% scale (PDKM pb20 > 70%, PDCHT pa/pm > 50%)
  const formatProb = (val, threshold = 50.0, alertKind = 'pdcht') => {
    if (val === null || val === undefined) {
      return <span className="prob-v2-val-empty">—</span>;
    }
    const num = Number(val);
    const isAlert = num > threshold;
    const alertClass = isAlert
      ? (alertKind === 'pdkm' ? 'prob-v2-val-alert-pdkm' : 'prob-v2-val-alert-pdcht')
      : '';
    return (
      <span className={`prob-v2-val ${alertClass}`}>
        {num.toFixed(1)}%
      </span>
    );
  };

  const handleResetFilters = () => {
    setSearchQuery('');
    setKabupatenFilter('ALL');
    if (activeVintageCatalog.length > 0) {
      const latestV = activeVintageCatalog[0];
      setSelectedIssueDate(latestV.issue_date);
      if (latestV.target_periods?.length > 0) {
        setSelectedPeriodId(latestV.target_periods[0].period_id);
      }
    }
  };

  return (
    <div className="prob-v2-page">
      {/* 1. Compact Operational Page Header (shown only when standalone) */}
      {!embeddedMode && (
      <div className="prob-v2-header">
        <div className="prob-v2-title-group">
          <div className="prob-v2-icon-box">
            <Percent size={20} />
          </div>
          <div>
            <div className="prob-v2-title-row">
              <h2 className="prob-v2-title">Tabel Prakiraan Probabilistik ECMWF</h2>
              <span className="prob-v2-res-pill">{resolution}</span>
            </div>
            <p className="prob-v2-desc">
              Prakiraan probabilistik ensemble ECMWF 57 pos Kepulauan Riau · Ambang pemicu <strong>PDKM (pb20) &gt; 70.0%</strong> &amp; <strong>PDCHT &gt; 50.0%</strong>
            </p>
          </div>
        </div>

        <div className="prob-v2-header-right">
          <div className="prob-v2-meta-cards">
            <div className="prob-v2-meta-card">
              <span className="prob-v2-meta-label">Cakupan</span>
              <span className="prob-v2-meta-value">{probRows.length || 57} Pos</span>
            </div>
            <div className="prob-v2-meta-card">
              <span className="prob-v2-meta-label">Penerbitan (Vintage)</span>
              <span className="prob-v2-meta-value font-mono">
                <span className={`prob-v2-status-dot ${isLatestVintage ? '' : 'historic'}`} />
                {activeIssue || 'Tidak tersedia'}
              </span>
            </div>
          </div>

          <div className="prob-v2-actions">
            {onOpenIngestion && (
              <button
                type="button"
                className="prob-v2-btn-primary"
                onClick={() => onOpenIngestion(resolutionMode === 'BULANAN' ? 'PROBABILITAS_BULANAN' : 'PROBABILITAS_DASARIAN')}
                title="Buka modul upload file Excel Probabilitas ECMWF"
              >
                <UploadCloud size={15} />
                <span>Input / Pembaruan Data</span>
              </button>
            )}
            {onOpenManagement && (
              <button
                type="button"
                className="prob-v2-btn-secondary"
                onClick={() => onOpenManagement('CORRECTIONS', 'PROBABILITAS')}
                title="Buka panel Kelola Vintage Probabilitas ECMWF"
              >
                <ShieldAlert size={14} className="text-rose-600" />
                <span>Kelola Vintage</span>
              </button>
            )}
          </div>
        </div>
      </div>
      )}

      {/* 2. Unified Filter Bar (Resolution switch omitted when embeddedMode=true) */}
      <div className="prob-v2-controls-card">
        <div className="prob-v2-controls-top">
          {!embeddedMode ? (
          <div className="prob-v2-seg-wrap">
            <span className="prob-v2-seg-label">Resolusi Prakiraan</span>
            <div className="prob-v2-segmented" role="group" aria-label="Resolusi Probabilitas">
              <button
                type="button"
                className={`prob-v2-seg-btn ${resolutionMode === 'DASARIAN' ? 'active' : ''}`}
                onClick={() => handleSwitchResolution('DASARIAN')}
                aria-pressed={resolutionMode === 'DASARIAN'}
              >
                <span>Dasarian</span>
                <span className="prob-v2-seg-sub">(pb20, pa150, pa200, pa300)</span>
              </button>
              <button
                type="button"
                className={`prob-v2-seg-btn ${resolutionMode === 'BULANAN' ? 'active' : ''}`}
                onClick={() => handleSwitchResolution('BULANAN')}
                aria-pressed={resolutionMode === 'BULANAN'}
              >
                <span>Bulanan</span>
                <span className="prob-v2-seg-sub">(pa300, pa400, pa500)</span>
              </button>
            </div>
          </div>
          ) : (
          <div className="ecmwf-inline-title-row">
            <h3 className="ecmwf-inline-title">Tabel Prakiraan Probabilistik ECMWF</h3>
            <span className="ecmwf-inline-meta">Cakupan: {probRows.length || 57} Pos</span>
            <span className="ecmwf-inline-meta font-mono">
              <span className={`prob-v2-status-dot ${isLatestVintage ? '' : 'historic'}`} />
              Vintage: {activeIssue || 'Tidak tersedia'}
            </span>
          </div>
          )}

          <div className="prob-v2-count-summary flex items-center flex-wrap gap-2">
            {adjustedOverridesCount > 0 && (
              <span className="fc-adj-count-pill">
                {adjustedOverridesCount} nilai disesuaikan
              </span>
            )}
            <button
              type="button"
              className={`fc-edit-toggle-btn ${editMode ? 'active' : ''}`}
              onClick={() => {
                setEditMode((prev) => !prev);
                setEditingRow(null);
                setAdjustBanner('');
              }}
              title="Aktifkan mode penyesuaian nilai probabilitas tanpa menimpa data asli model"
            >
              <Edit3 size={13} />
              <span>{editMode ? 'Selesai Edit' : 'Edit / Sesuaikan'}</span>
            </button>
            <span>
              Menampilkan <strong>{filteredRows.length}</strong> dari <strong>{probRows.length}</strong> pos
            </span>
          </div>
        </div>

        {editMode && (
          <div className="fc-edit-mode-bar" role="status">
            <span>
              <strong>Mode Penyesuaian Aktif:</strong> Klik sel <strong>BN / N / AN (%)</strong> pada baris pos untuk menyesuaikan probabilitas (total wajib 100%) atau mengembalikan ke nilai asli model.
            </span>
          </div>
        )}

        {adjustBanner && (
          <div className="fc-adjust-toast" role="status">
            <Check size={14} />
            <span>{adjustBanner}</span>
            <button type="button" onClick={() => setAdjustBanner('')} aria-label="Tutup notifikasi">
              <X size={13} />
            </button>
          </div>
        )}

        <div className="prob-v2-filter-row">
          <div className="prob-v2-field prob-v2-field-period">
            <label className="prob-v2-label" htmlFor="prob-vintage-select">Periode Vintage (Rilis)</label>
            <select
              id="prob-vintage-select"
              className="prob-v2-select font-mono"
              value={selectedIssueDate}
              onChange={(e) => handleSelectVintage(e.target.value)}
              disabled={activeVintageCatalog.length === 0}
            >
              {activeVintageCatalog.length === 0 ? (
                <option value="">Belum Ada Vintage</option>
              ) : (
                activeVintageCatalog.map((v, idx) => {
                  const unitLbl = resolutionMode === 'BULANAN' ? 'Bulan' : 'Dasarian';
                  return (
                    <option key={v.issue_date} value={v.issue_date}>
                      {v.issue_label || v.issue_date} ({v.periods_count} {unitLbl}) {idx === 0 ? '— Terbaru' : ''}
                    </option>
                  );
                })
              )}
            </select>
          </div>

          <div className="prob-v2-field prob-v2-field-period">
            <label className="prob-v2-label" htmlFor="prob-period-select">Periode Target</label>
            <select
              id="prob-period-select"
              className="prob-v2-select font-mono"
              value={selectedPeriodId}
              onChange={(e) => setSelectedPeriodId(e.target.value)}
              disabled={dependentPeriodsList.length === 0}
            >
              {dependentPeriodsList.length === 0 ? (
                <option value="">Belum ada periode target</option>
              ) : (
                dependentPeriodsList.map((p) => (
                  <option key={p.period_id} value={p.period_id}>
                    {p.label || p.period_id} {p.date_range ? `(${p.date_range})` : ''}
                  </option>
                ))
              )}
            </select>
          </div>

          <div className="prob-v2-field">
            <label className="prob-v2-label" htmlFor="prob-kab-select">Wilayah</label>
            <select
              id="prob-kab-select"
              className="prob-v2-select"
              value={kabupatenFilter}
              onChange={(e) => setKabupatenFilter(e.target.value)}
            >
              <option value="ALL">Semua Kabupaten/Kota</option>
              {kabupatenList.map((kab) => (
                <option key={kab} value={kab}>{kab}</option>
              ))}
            </select>
          </div>

          <div className="prob-v2-field prob-v2-field-search">
            <label className="prob-v2-label" htmlFor="prob-station-search">Cari Stasiun</label>
            <div className="prob-v2-search-box">
              <Search size={14} className="prob-v2-search-icon" />
              <input
                id="prob-station-search"
                type="text"
                className="prob-v2-input"
                placeholder="Cari nama stasiun, ID pos, atau wilayah..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
              />
              {searchQuery && (
                <button
                  type="button"
                  className="prob-v2-search-clear"
                  onClick={() => setSearchQuery('')}
                  aria-label="Hapus pencarian"
                >
                  &times;
                </button>
              )}
            </div>
          </div>

          <button
            type="button"
            className="prob-v2-btn-reset"
            onClick={handleResetFilters}
            title="Reset filter wilayah, pencarian, dan kembalikan ke vintage aktif"
          >
            <RotateCcw size={13} />
            <span>Reset</span>
          </button>
        </div>
      </div>

      {/* 3. Probability Table Card (Single Scroll Container + Proper Sticky Header) */}
      <div className="prob-v2-table-card">
        {loading && (
          <div className="prob-v2-loading">
            <div className="prob-v2-spinner" />
            <span>Memuat parameter probabilitas ECMWF...</span>
          </div>
        )}

        {error && (
          <div className="prob-v2-error">
            <AlertCircle size={16} />
            <span>{error}</span>
          </div>
        )}

        {!loading && !error && (
          <div className="prob-v2-scroll">
            <table className="prob-v2-table">
              <thead>
                <tr>
                  <th className="prob-v2-col-no col-center">No</th>
                  <th className="prob-v2-col-id">ID Pos</th>
                  <th className="prob-v2-col-name">Nama Pos Hujan</th>
                  <th style={{ minWidth: '150px' }}>Wilayah</th>
                  <th style={{ minWidth: '112px' }} className="col-center">Issue Date</th>
                  {resolution === 'DASARIAN' ? (
                    <>
                      <th className="col-num col-pdkm" style={{ minWidth: '116px' }} title="Peluang CH Dasarian < 20 mm (PDKM)">
                        pb20
                        <span className="prob-v2-th-sub">&lt; 20 mm</span>
                      </th>
                      <th className="col-num col-pdcht" style={{ minWidth: '116px' }} title="Peluang CH Dasarian > 150 mm (PDCHT Waspada)">
                        pa150
                        <span className="prob-v2-th-sub">&gt; 150 mm</span>
                      </th>
                      <th className="col-num col-pdcht" style={{ minWidth: '116px' }} title="Peluang CH Dasarian > 200 mm (PDCHT Siaga)">
                        pa200
                        <span className="prob-v2-th-sub">&gt; 200 mm</span>
                      </th>
                      <th className="col-num col-pdcht" style={{ minWidth: '116px' }} title="Peluang CH Dasarian > 300 mm (PDCHT Awas)">
                        pa300
                        <span className="prob-v2-th-sub">&gt; 300 mm</span>
                      </th>
                    </>
                  ) : (
                    <>
                      <th className="col-num col-pdcht" style={{ minWidth: '130px' }} title="Peluang CH Bulanan > 300 mm (PDCHT Waspada)">
                        pa300
                        <span className="prob-v2-th-sub">&gt; 300 mm/bln</span>
                      </th>
                      <th className="col-num col-pdcht" style={{ minWidth: '130px' }} title="Peluang CH Bulanan > 400 mm (PDCHT Siaga)">
                        pa400
                        <span className="prob-v2-th-sub">&gt; 400 mm/bln</span>
                      </th>
                      <th className="col-num col-pdcht" style={{ minWidth: '130px' }} title="Peluang CH Bulanan > 500 mm (PDCHT Awas)">
                        pa500
                        <span className="prob-v2-th-sub">&gt; 500 mm/bln</span>
                      </th>
                    </>
                  )}
                  <th className="col-num" style={{ minWidth: '156px' }} title="Probabilitas Sifat Hujan Bawah Normal / Normal / Atas Normal (Total 100%)">
                    BN / N / AN
                    <span className="prob-v2-th-sub">Tersil (%)</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {filteredRows.length === 0 ? (
                  <tr>
                    <td colSpan={resolution === 'DASARIAN' ? 10 : 9} className="py-12 text-center text-slate-400 italic">
                      Tidak ada rekaman data probabilitas untuk periode {selectedPeriodId}.
                    </td>
                  </tr>
                ) : (
                  filteredRows.map((r, idx) => (
                    <tr key={r.station_id}>
                      <td className="prob-v2-col-no col-center font-mono text-slate-400 text-xs">
                        {idx + 1}
                      </td>
                      <td className="prob-v2-col-id font-mono text-slate-900 font-semibold">
                        {r.station_id}
                      </td>
                      <td className="prob-v2-col-name text-slate-800 font-medium">
                        {r.station_name}
                      </td>
                      <td className="text-slate-600">
                        {r.kabupaten || '—'}
                      </td>
                      <td className="col-center font-mono text-slate-500 text-xs">
                        {r.forecast_issue && r.forecast_issue !== 'TIDAK_TERSEDIA' ? r.forecast_issue : '—'}
                      </td>
                      {resolution === 'DASARIAN' ? (
                        <>
                          <td className="col-num">
                            {formatProb(r.prob_below20, 70.0, 'pdkm')}
                          </td>
                          <td className="col-num">
                            {formatProb(r.prob_above150, 50.0, 'pdcht')}
                          </td>
                          <td className="col-num">
                            {formatProb(r.prob_above200, 50.0, 'pdcht')}
                          </td>
                          <td className="col-num">
                            {formatProb(r.prob_above300, 50.0, 'pdcht')}
                          </td>
                        </>
                      ) : (
                        <>
                          <td className="col-num">
                            {formatProb(r.prob_month_above300, 50.0, 'pdcht')}
                          </td>
                          <td className="col-num">
                            {formatProb(r.prob_month_above400, 50.0, 'pdcht')}
                          </td>
                          <td className="col-num">
                            {formatProb(r.prob_month_above500, 50.0, 'pdcht')}
                          </td>
                        </>
                      )}
                      <td
                        className={`col-num ${editMode ? 'fc-cell-editable' : ''} ${r.is_adjusted ? 'fc-cell-adjusted' : ''}`}
                        onClick={() => openProbEditor(r)}
                        title={
                          r.is_adjusted
                            ? `Disesuaikan — BN ${r.prob_bn}% / N ${r.prob_n}% / AN ${r.prob_an}%${r.adjustment_note ? ` · Alasan: ${r.adjustment_note}` : ''}`
                            : editMode
                              ? 'Klik untuk menyesuaikan probabilitas BN / N / AN (%)'
                              : undefined
                        }
                      >
                        <div className="fc-cell-val-wrap">
                          {r.prob_bn !== null && r.prob_bn !== undefined ? (
                            <span className="prob-v2-val font-mono">
                              {Number(r.prob_bn).toFixed(0)}/{Number(r.prob_n).toFixed(0)}/{Number(r.prob_an).toFixed(0)}%
                            </span>
                          ) : (
                            <span className="prob-v2-val-empty">—</span>
                          )}
                          {r.is_adjusted && (
                            <span className="fc-adjusted-badge">Disesuaikan</span>
                          )}
                          {editMode && (
                            <Edit3 size={12} className="fc-edit-cell-icon" aria-hidden="true" />
                          )}
                        </div>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        )}

        {/* 4. Clean Table Footer */}
        <div className="prob-v2-footer">
          <div className="prob-v2-footer-meta">
            <span>
              Menampilkan <strong>{filteredRows.length}</strong> dari <strong>{probRows.length}</strong> Stasiun Master
              {searchQuery ? ` (disaring: "${searchQuery}")` : ''}
            </span>
            <span className={`prob-v2-vintage-tag ${isLatestVintage ? '' : 'historic'}`}>
              <span className={`prob-v2-status-dot ${isLatestVintage ? '' : 'historic'}`} />
              {isLatestVintage ? 'Vintage Aktif Terbaru' : 'Vintage Historis'}
            </span>
          </div>
          <div className="prob-v2-legend">
            <span className="prob-v2-legend-item">
              <span className="prob-v2-swatch pdkm" />
              PDKM (pb20 &gt; 70.0%)
            </span>
            <span className="prob-v2-legend-item">
              <span className="prob-v2-swatch pdcht" />
              PDCHT (pa &gt; 50.0%)
            </span>
          </div>
        </div>
      </div>

      {/* Inline Adjustment Popover Modal (Probabilitas BN/N/AN) */}
      {editingRow && (
        <div className="fc-adj-modal-backdrop" onClick={closeProbEditor}>
          <div className="fc-adj-modal-card" onClick={(e) => e.stopPropagation()}>
            <div className="fc-adj-modal-head">
              <div>
                <h4 className="fc-adj-modal-title">Penyesuaian Probabilitas (BN / N / AN)</h4>
                <p className="fc-adj-modal-sub">
                  {editingRow.station_name} ({editingRow.station_id}) · Periode {selectedPeriodId}
                </p>
              </div>
              <button type="button" className="fc-adj-close-btn" onClick={closeProbEditor} aria-label="Tutup">
                <X size={16} />
              </button>
            </div>

            <form onSubmit={handleSaveProbAdjustment} className="fc-adj-form">
              <div className="fc-adj-raw-box">
                <span>Nilai Asli Model:</span>
                <strong className="font-mono">
                  {editingRow.raw_value?.bn !== null && editingRow.raw_value?.bn !== undefined
                    ? `BN ${editingRow.raw_value.bn}% / N ${editingRow.raw_value.n}% / AN ${editingRow.raw_value.an}%`
                    : 'Mengikuti bawaan model'}
                </strong>
              </div>

              <div className="fc-prob-grid-3">
                <label className="fc-adj-field">
                  <span>Bawah Normal (BN %)</span>
                  <input
                    type="number"
                    step="0.1"
                    min="0"
                    max="100"
                    required
                    autoFocus
                    className="fc-adj-input font-mono"
                    value={editBn}
                    onChange={(e) => setEditBn(e.target.value)}
                  />
                </label>
                <label className="fc-adj-field">
                  <span>Normal (N %)</span>
                  <input
                    type="number"
                    step="0.1"
                    min="0"
                    max="100"
                    required
                    className="fc-adj-input font-mono"
                    value={editN}
                    onChange={(e) => setEditN(e.target.value)}
                  />
                </label>
                <label className="fc-adj-field">
                  <span>Atas Normal (AN %)</span>
                  <input
                    type="number"
                    step="0.1"
                    min="0"
                    max="100"
                    required
                    className="fc-adj-input font-mono"
                    value={editAn}
                    onChange={(e) => setEditAn(e.target.value)}
                  />
                </label>
              </div>

              <div className={`fc-prob-sum-bar ${isProbSumValid ? 'valid' : 'invalid'}`}>
                <span className="font-mono">
                  Total: <strong>{parsedProbSum !== null ? `${parsedProbSum.toFixed(1)}%` : '—'}</strong>
                  {!isProbSumValid && ' (Harus 100%)'}
                </span>
                <button
                  type="button"
                  className="fc-normalize-btn"
                  onClick={handleNormalizeTo100}
                >
                  <Sliders size={12} />
                  <span>Normalisasi ke 100%</span>
                </button>
              </div>

              <label className="fc-adj-field">
                <span>Catatan Alasan (Opsional)</span>
                <input
                  type="text"
                  maxLength={300}
                  className="fc-adj-input"
                  placeholder="Contoh: Koreksi lokal berdasarkan analisis dinamika atmosfer"
                  value={editNote}
                  onChange={(e) => setEditNote(e.target.value)}
                />
              </label>

              {adjustError && (
                <div className="fc-adj-error" role="alert">
                  <AlertCircle size={14} />
                  <span>{adjustError}</span>
                </div>
              )}

              <div className="fc-adj-actions">
                {editingRow.is_adjusted && (
                  <button
                    type="button"
                    className="fc-adj-btn-reset"
                    disabled={savingAdjust}
                    onClick={handleResetProbAdjustment}
                  >
                    <RotateCcw size={13} />
                    <span>Reset ke Asli</span>
                  </button>
                )}
                <div className="fc-adj-actions-right">
                  <button
                    type="button"
                    className="fc-adj-btn-cancel"
                    onClick={closeProbEditor}
                    disabled={savingAdjust}
                  >
                    Batal
                  </button>
                  <button
                    type="submit"
                    className="fc-adj-btn-save"
                    disabled={savingAdjust || !isProbSumValid}
                  >
                    <Check size={14} />
                    <span>{savingAdjust ? 'Menyimpan...' : 'Simpan'}</span>
                  </button>
                </div>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
