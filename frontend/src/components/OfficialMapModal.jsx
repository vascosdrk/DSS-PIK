import React, { useState, useEffect, useMemo, useCallback, useRef } from 'react';
import {
  X,
  Map,
  Download,
  AlertTriangle,
  CheckCircle2,
  Sparkles,
  Loader2,
  ShieldCheck,
  Info,
  Code2,
  Copy,
  Check,
  FileCode,
  AlertCircle,
  Search,
  Layers,
  ArrowUp,
  CheckSquare,
  Save
} from 'lucide-react';
import { API_BASE_URL, API_ENDPOINTS, INSTITUTION_NAME, authFetch } from '../config';

export const REGENCY_LIST = [
  { id: 'BINTAN', name: 'Kabupaten Bintan', code: '21.01' },
  { id: 'KARIMUN', name: 'Kabupaten Karimun', code: '21.02' },
  { id: 'KEPULAUAN ANAMBAS', name: 'Kabupaten Kepulauan Anambas', code: '21.05' },
  { id: 'KOTA BATAM', name: 'Kota Batam', code: '21.71' },
  { id: 'KOTA TANJUNGPINANG', name: 'Kota Tanjungpinang', code: '21.72' },
  { id: 'LINGGA', name: 'Kabupaten Lingga', code: '21.04' },
  { id: 'NATUNA', name: 'Kabupaten Natuna', code: '21.03' },
];

const KABKOT_SHORT_LABELS = {
  'BATAM': 'Batam',
  'KOTA BATAM': 'Batam',
  'BINTAN': 'Bintan',
  'KARIMUN': 'Karimun',
  'KEPULAUAN ANAMBAS': 'Anambas',
  'LINGGA': 'Lingga',
  'NATUNA': 'Natuna',
  'TANJUNGPINANG': 'Tanjungpinang',
  'KOTA TANJUNGPINANG': 'Tanjungpinang',
};

export default function OfficialMapModal({
  isOpen,
  onClose,
  periodId = '2026-09-das2',
  periodLabel = 'Dasarian II September 2026',
  activeHazardTab = 'PDKM', // Live filter context from Peringatan Dini ('PDKM' | 'PDCHT')
  pdchtResolution = 'DASARIAN', // Live PDCHT resolution ('DASARIAN' | 'BULANAN' | 'DASARIAN+BULANAN')
  stations = [],
  currentUser,
  onResultSaved,
}) {
  const bodyScrollRef = useRef(null);

  // Dynamic 80 official kecamatan recommendations (PDCHT strictly DASARIAN for JPG)
  const [kecamatanRecs, setKecamatanRecs] = useState(null);
  const [loadingRecs, setLoadingRecs] = useState(false);

  // Per-kecamatan forecaster decisions (all 80 official kecamatan)
  const [decisions, setDecisions] = useState({});
  const [manualEditedIds, setManualEditedIds] = useState(() => new Set());
  const [confirmedKabkot, setConfirmedKabkot] = useState({});
  const [finalNarrative, setFinalNarrative] = useState('');
  const [changeNotes, setChangeNotes] = useState('');

  // Filter & bulk controls
  const [activeKabkotTab, setActiveKabkotTab] = useState('ALL');
  const [filterStatus, setFilterStatus] = useState('ALL');
  const [searchTerm, setSearchTerm] = useState('');
  const [bulkStatus, setBulkStatus] = useState('AMAN');

  // 1 & 2. Staged JPG Generation State (Generate PDKM / Generate PDCHT -> JPG only, NOT saved)
  const [generatingJpgHazard, setGeneratingJpgHazard] = useState(null); // 'PDKM' | 'PDCHT' | null
  const [generateError, setGenerateError] = useState(null);
  const [stagedJpgResult, setStagedJpgResult] = useState(null);
  const [stagedJpgBlobUrl, setStagedJpgBlobUrl] = useState(null);

  // Explicit Save State (Simpan Hasil — only available after JPG preview exists)
  const [savingResult, setSavingResult] = useState(false);
  const [saveError, setSaveError] = useState(null);
  const [savedConfirmation, setSavedConfirmation] = useState(null);

  // 3. Context-Aware Generate JSON State (follows live activeHazardTab + pdchtResolution; NO dropdown)
  const [generatingJson, setGeneratingJson] = useState(false);
  const [jsonError, setJsonError] = useState(null);
  const [jsonResult, setJsonResult] = useState(null);
  const [jsonPreviewOpen, setJsonPreviewOpen] = useState(false);
  const [copiedJson, setCopiedJson] = useState(false);

  // Cleanup preview object URL
  useEffect(() => {
    return () => {
      if (stagedJpgBlobUrl) URL.revokeObjectURL(stagedJpgBlobUrl);
    };
  }, [stagedJpgBlobUrl]);

  // ESC key handler
  useEffect(() => {
    if (!isOpen) return;
    const handleKeyDown = (e) => {
      if (e.key === 'Escape') {
        if (jsonPreviewOpen) {
          setJsonPreviewOpen(false);
        } else {
          onClose();
        }
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isOpen, jsonPreviewOpen, onClose]);

  // Dynamic official 80-kecamatan list from backend GDB-backed API
  const kecamatanList = useMemo(() => {
    const raw = kecamatanRecs?.kecamatan || [];
    return raw.map((k) => ({
      id: k.kecamatan_id,
      name: k.kecamatan_name || k.kecamatan_id,
      kabkot: String(k.kabkot || k.parent_region_name || '').toUpperCase(),
      kdcpum: k.kdcpum || '',
      stationsCount: Number(k.stations_count || 0),
    }));
  }, [kecamatanRecs]);

  // Dynamic Kab/Kota tabs (Total = 80 official kecamatan)
  const kabkotTabs = useMemo(() => {
    const countsByKab = {};
    kecamatanList.forEach((k) => {
      countsByKab[k.kabkot] = (countsByKab[k.kabkot] || 0) + 1;
    });
    const sortedKabs = Object.keys(countsByKab).sort();
    return [
      { id: 'ALL', name: 'Semua', count: kecamatanList.length },
      ...sortedKabs.map((kab) => ({
        id: kab,
        name: KABKOT_SHORT_LABELS[kab] || kab,
        count: countsByKab[kab],
      })),
    ];
  }, [kecamatanList]);

  const kecamatanRecMap = useMemo(() => {
    const map = {};
    (kecamatanRecs?.kecamatan || []).forEach((k) => {
      map[k.kecamatan_id] = k;
    });
    return map;
  }, [kecamatanRecs]);

  // Helper: fetch authenticated blob URL for JPG preview
  const loadAuthenticatedImageBlob = useCallback(async (url) => {
    if (!url) return null;
    try {
      const fullUrl = url.startsWith('http') ? url : `${API_BASE_URL}${url}`;
      const res = await authFetch(fullUrl);
      if (!res.ok) return null;
      const blob = await res.blob();
      return URL.createObjectURL(blob);
    } catch {
      return null;
    }
  }, []);

  // Helper: authenticated JPG download
  const triggerAuthenticatedDownload = useCallback(async (url, fallbackFilename) => {
    if (!url) return;
    try {
      const fullUrl = url.startsWith('http') ? url : `${API_BASE_URL}${url}`;
      const res = await authFetch(fullUrl);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const blob = await res.blob();
      const objUrl = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = objUrl;
      a.download = fallbackFilename || 'peta_dss_pik.jpg';
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(objUrl), 2500);
    } catch (err) {
      alert(`Gagal mengunduh file: ${err.message}`);
    }
  }, []);

  // Helper: direct browser JSON download from memory
  const triggerJsonObjectDownload = useCallback((geojsonObj, filename) => {
    const blob = new Blob([JSON.stringify(geojsonObj, null, 2)], { type: 'application/json' });
    const objUrl = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = objUrl;
    a.download = filename || 'output_dss_pik.json';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(objUrl), 2500);
  }, []);

  const buildDecisionsFromDss = useCallback((recData) => {
    const init = {};
    (recData?.kecamatan || []).forEach((recObj) => {
      const pdkmLvl = String(recObj?.pdkm?.recommended_level || 'INSUFFICIENT_DATA').toUpperCase();
      const pdchtLvl = String(recObj?.pdcht?.recommended_level || 'INSUFFICIENT_DATA').toUpperCase();
      const pdkmActive = ['WASPADA', 'SIAGA', 'AWAS'].includes(pdkmLvl);
      const pdchtActive = ['WASPADA', 'SIAGA', 'AWAS'].includes(pdchtLvl);

      if (pdkmActive && !pdchtActive) {
        init[recObj.kecamatan_id] = { warningType: 'PDKM', classification: pdkmLvl, overrideReason: '' };
      } else if (pdchtActive && !pdkmActive) {
        init[recObj.kecamatan_id] = { warningType: 'PDCHT', classification: pdchtLvl, overrideReason: '' };
      } else if (pdkmActive && pdchtActive) {
        init[recObj.kecamatan_id] = { warningType: 'PDKM', classification: pdkmLvl, overrideReason: '' };
      } else if (pdkmLvl === 'INSUFFICIENT_DATA' && pdchtLvl === 'INSUFFICIENT_DATA') {
        init[recObj.kecamatan_id] = { warningType: 'NONE', classification: 'INSUFFICIENT_DATA', overrideReason: '' };
      } else {
        init[recObj.kecamatan_id] = { warningType: 'NONE', classification: 'AMAN', overrideReason: '' };
      }
    });
    return init;
  }, []);

  // Load 80 official kecamatan DSS recommendations (PDCHT strictly DASARIAN)
  const fetchRecommendations = useCallback(async () => {
    if (!periodId) return;
    setLoadingRecs(true);
    try {
      const res = await authFetch(
        API_ENDPOINTS.KECAMATAN_WARNINGS_RECOMMENDATIONS(periodId, 50.0, 'DASARIAN')
      );
      if (res.ok) {
        const recData = await res.json();
        setKecamatanRecs(recData);
        setDecisions(buildDecisionsFromDss(recData));
      }
    } catch (err) {
      console.warn('Gagal memuat rekomendasi 80 kecamatan:', err);
    } finally {
      setLoadingRecs(false);
    }
  }, [periodId, buildDecisionsFromDss]);

  useEffect(() => {
    if (isOpen) {
      setStagedJpgResult(null);
      setGenerateError(null);
      setSaveError(null);
      setSavedConfirmation(null);
      setJsonResult(null);
      setJsonError(null);
      setConfirmedKabkot({});
      setManualEditedIds(new Set());
      setFinalNarrative('');
      setChangeNotes('');
      fetchRecommendations();
    }
  }, [isOpen, periodId, fetchRecommendations]);

  // Single kecamatan setter
  const handleQuickStatusSet = (kecId, unifiedValue) => {
    setManualEditedIds((prev) => {
      const next = new Set(prev);
      next.add(kecId);
      return next;
    });
    setDecisions((prev) => {
      let wType = 'NONE';
      let classification = 'AMAN';
      if (unifiedValue === 'AMAN') {
        wType = 'NONE';
        classification = 'AMAN';
      } else if (unifiedValue === 'INSUFFICIENT_DATA') {
        wType = 'NONE';
        classification = 'INSUFFICIENT_DATA';
      } else if (unifiedValue.startsWith('PDKM_')) {
        wType = 'PDKM';
        classification = unifiedValue.replace('PDKM_', '');
      } else if (unifiedValue.startsWith('PDCHT_')) {
        wType = 'PDCHT';
        classification = unifiedValue.replace('PDCHT_', '');
      }
      return {
        ...prev,
        [kecId]: {
          ...(prev[kecId] || {}),
          warningType: wType,
          classification,
        },
      };
    });
  };

  const handleBulkApply = () => {
    const targetItems = activeKabkotTab === 'ALL'
      ? kecamatanList
      : kecamatanList.filter((k) => k.kabkot === activeKabkotTab);

    setManualEditedIds((prev) => {
      const next = new Set(prev);
      targetItems.forEach((item) => next.add(item.id));
      return next;
    });
    setDecisions((prev) => {
      const next = { ...prev };
      targetItems.forEach((item) => {
        if (bulkStatus === 'AMAN') {
          next[item.id] = { ...(next[item.id] || {}), warningType: 'NONE', classification: 'AMAN' };
        } else if (bulkStatus === 'INSUFFICIENT_DATA') {
          next[item.id] = { ...(next[item.id] || {}), warningType: 'NONE', classification: 'INSUFFICIENT_DATA' };
        } else if (bulkStatus.startsWith('PDKM_')) {
          next[item.id] = { ...(next[item.id] || {}), warningType: 'PDKM', classification: bulkStatus.replace('PDKM_', '') };
        } else if (bulkStatus.startsWith('PDCHT_')) {
          next[item.id] = { ...(next[item.id] || {}), warningType: 'PDCHT', classification: bulkStatus.replace('PDCHT_', '') };
        }
      });
      return next;
    });
  };

  const handleApplyAllRecommendations = () => {
    if (!kecamatanRecs) return;
    setDecisions(buildDecisionsFromDss(kecamatanRecs));
    setManualEditedIds(new Set());
    setConfirmedKabkot({});
  };

  const handleToggleConfirmKabkot = (kabId) => {
    setConfirmedKabkot((prev) => ({ ...prev, [kabId]: !prev[kabId] }));
  };

  const handleScrollToTop = () => {
    if (bodyScrollRef.current) {
      bodyScrollRef.current.scrollTo({ top: 0, behavior: 'smooth' });
    }
  };

  const checkKecamatanOverride = useCallback((kecId) => {
    const recObj = kecamatanRecMap[kecId];
    const dec = decisions[kecId];
    if (!recObj || !dec) return false;
    const pdkmRec = String(recObj?.pdkm?.recommended_level || 'INSUFFICIENT_DATA').toUpperCase();
    const pdchtRec = String(recObj?.pdcht?.recommended_level || 'INSUFFICIENT_DATA').toUpperCase();
    if (dec.warningType === 'PDKM') return dec.classification !== pdkmRec;
    if (dec.warningType === 'PDCHT') return dec.classification !== pdchtRec;
    if (dec.classification === 'INSUFFICIENT_DATA') {
      return !(pdkmRec === 'INSUFFICIENT_DATA' && pdchtRec === 'INSUFFICIENT_DATA');
    }
    return ['WASPADA', 'SIAGA', 'AWAS'].includes(pdkmRec) || ['WASPADA', 'SIAGA', 'AWAS'].includes(pdchtRec);
  }, [kecamatanRecMap, decisions]);

  const filteredKecamatanList = useMemo(() => {
    const q = searchTerm.trim().toLowerCase();
    return kecamatanList.filter((item) => {
      if (activeKabkotTab !== 'ALL' && item.kabkot !== activeKabkotTab) return false;
      if (q && !item.name.toLowerCase().includes(q) && !item.kabkot.toLowerCase().includes(q)) return false;
      if (filterStatus !== 'ALL') {
        const dec = decisions[item.id] || { warningType: 'NONE', classification: 'AMAN' };
        if (filterStatus === 'INSUFFICIENT_DATA') {
          return dec.classification === 'INSUFFICIENT_DATA';
        }
        if (filterStatus === 'AMAN') {
          return dec.warningType === 'NONE' && dec.classification === 'AMAN';
        }
        return dec.warningType !== 'NONE' && dec.classification === filterStatus;
      }
      return true;
    });
  }, [kecamatanList, activeKabkotTab, searchTerm, filterStatus, decisions]);

  const statusCounts = useMemo(() => {
    let waspada = 0;
    let siaga = 0;
    let awas = 0;
    let aman = 0;
    let insufficient = 0;

    const targetList = activeKabkotTab === 'ALL'
      ? kecamatanList
      : kecamatanList.filter((k) => k.kabkot === activeKabkotTab);

    targetList.forEach((item) => {
      const dec = decisions[item.id];
      if (!dec || dec.classification === 'INSUFFICIENT_DATA') {
        insufficient++;
      } else if (dec.warningType === 'NONE' || dec.classification === 'AMAN') {
        aman++;
      } else if (dec.classification === 'WASPADA') {
        waspada++;
      } else if (dec.classification === 'SIAGA') {
        siaga++;
      } else if (dec.classification === 'AWAS') {
        awas++;
      }
    });

    return { waspada, siaga, awas, aman, insufficient, total: targetList.length };
  }, [kecamatanList, decisions, activeKabkotTab]);

  // Build 80-kecamatan payload
  const buildKecamatanDecisionsPayload = useCallback(() => {
    const kecamatanDecisionsMap = {};
    const regencyDecisionsMap = {};

    kecamatanList.forEach((item) => {
      const dec = decisions[item.id] || {};
      let finalLevel = dec.classification || 'INSUFFICIENT_DATA';
      let finalType = dec.warningType || null;
      if (dec.warningType === 'NONE' || !dec.warningType) {
        finalLevel = dec.classification === 'INSUFFICIENT_DATA' ? 'INSUFFICIENT_DATA' : 'AMAN';
        finalType = null;
      }
      kecamatanDecisionsMap[item.id] = {
        warning_type: finalType,
        classification: finalLevel,
        level: finalLevel,
        override_reason: dec.overrideReason?.trim() || null,
      };
    });

    const levelOrder = { INSUFFICIENT_DATA: -1, AMAN: 0, WASPADA: 1, SIAGA: 2, AWAS: 3 };
    REGENCY_LIST.forEach((r) => {
      const regKab = r.id === 'KOTA BATAM' ? 'BATAM' : (r.id === 'KOTA TANJUNGPINANG' ? 'TANJUNGPINANG' : r.id);
      const kecsInReg = kecamatanList.filter((k) => k.kabkot === regKab || k.kabkot === r.id);
      let maxLvlNum = 0;
      let dominantType = null;
      kecsInReg.forEach((k) => {
        const kDec = kecamatanDecisionsMap[k.id];
        if (kDec && kDec.warning_type) {
          const lvlNum = levelOrder[kDec.classification] ?? 0;
          if (lvlNum > maxLvlNum) {
            maxLvlNum = lvlNum;
            dominantType = kDec.warning_type;
          }
        }
      });
      const maxLvl = ['AMAN', 'WASPADA', 'SIAGA', 'AWAS'][Math.max(0, maxLvlNum)];
      regencyDecisionsMap[r.id] = { warning_type: dominantType, classification: maxLvl, override_reason: null };
    });

    return { kecamatanDecisionsMap, regencyDecisionsMap };
  }, [kecamatanList, decisions]);

  // ACTION 1 & 2: Generate PDKM or Generate PDCHT (JPG ONLY — NOT saved automatically!)
  const handleGenerateJpg = async (targetHazard = 'PDKM') => {
    if (kecamatanList.length === 0) {
      setGenerateError('Daftar 80 kecamatan resmi belum termuat.');
      return;
    }

    setGeneratingJpgHazard(targetHazard);
    setGenerateError(null);
    setSaveError(null);
    setSavedConfirmation(null);
    setStagedJpgResult(null);
    if (stagedJpgBlobUrl) {
      URL.revokeObjectURL(stagedJpgBlobUrl);
      setStagedJpgBlobUrl(null);
    }

    try {
      const { kecamatanDecisionsMap, regencyDecisionsMap } = buildKecamatanDecisionsPayload();
      const res = await authFetch(API_ENDPOINTS.GENERATOR_OUTPUT_GENERATE_JPG, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          period_id: periodId,
          hazard_type: targetHazard,
          period_title: periodLabel,
          kecamatan_decisions: kecamatanDecisionsMap,
          regency_decisions: regencyDecisionsMap,
          final_narrative: finalNarrative.trim() || undefined,
          change_notes: changeNotes.trim() || undefined,
        }),
      });

      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `Gagal menghasilkan peta ${targetHazard} (HTTP ${res.status})`);
      }

      setStagedJpgResult(data);
      if (data.preview_url) {
        const blobUrl = await loadAuthenticatedImageBlob(data.preview_url);
        setStagedJpgBlobUrl(blobUrl);
      }
    } catch (err) {
      console.error('Generate JPG error:', err);
      setGenerateError(err.message || `Terjadi kesalahan saat menghasilkan peta JPG ${targetHazard}.`);
    } finally {
      setGeneratingJpgHazard(null);
    }
  };

  // EXPLICIT SAVE: Simpan Hasil (persists exact approved generation_id as FINAL without recalculating!)
  const handleSaveGeneratedResult = async () => {
    if (!stagedJpgResult?.generation_id || savingResult) return;

    setSavingResult(true);
    setSaveError(null);
    try {
      const res = await authFetch(API_ENDPOINTS.GENERATOR_OUTPUT_SAVE, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          generation_id: stagedJpgResult.generation_id,
          final_narrative: finalNarrative.trim() || undefined,
          change_notes: changeNotes.trim() || undefined,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `Gagal menyimpan hasil (HTTP ${res.status})`);
      }

      setSavedConfirmation(data);
      if (onResultSaved) onResultSaved(data);
    } catch (err) {
      console.error('Save result error:', err);
      setSaveError(err.message || 'Gagal menyimpan hasil peringatan dini.');
    } finally {
      setSavingResult(false);
    }
  };

  // ACTION 3: Context-Aware Generate JSON (follows live Peringatan Dini activeHazardTab + pdchtResolution; NO dropdown!)
  const handleGenerateJson = async () => {
    const contextHazard = activeHazardTab === 'PDCHT' ? 'PDCHT' : 'PDKM';
    const contextPdchtResolution = contextHazard === 'PDCHT' ? (pdchtResolution || 'DASARIAN') : 'DASARIAN';

    setGeneratingJson(true);
    setJsonError(null);
    try {
      // Only pass explicitly edited kecamatan overrides so backend evaluates the exact live context
      // (PDKM, PDCHT Dasarian, PDCHT Bulanan, or PDCHT Dasarian+Bulanan) without stale state overwrite
      const { kecamatanDecisionsMap } = buildKecamatanDecisionsPayload();
      const manualOverridesOnly = {};
      manualEditedIds.forEach((kid) => {
        if (kecamatanDecisionsMap[kid]) {
          manualOverridesOnly[kid] = kecamatanDecisionsMap[kid];
        }
      });

      const res = await authFetch(API_ENDPOINTS.GENERATOR_OUTPUT_GENERATE_JSON, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          period_id: periodId,
          hazard_type: contextHazard,
          pdcht_resolution: contextPdchtResolution,
          period_title: periodLabel,
          kecamatan_decisions: manualOverridesOnly,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `Gagal menghasilkan JSON ${contextHazard} (HTTP ${res.status})`);
      }
      setJsonResult(data);
      setJsonPreviewOpen(true);
    } catch (err) {
      console.error('Generate JSON error:', err);
      setJsonError(err.message || `Gagal menghasilkan JSON ${contextHazard}.`);
    } finally {
      setGeneratingJson(false);
    }
  };

  const handleCopyJson = () => {
    if (!jsonResult?.geojson) return;
    navigator.clipboard.writeText(JSON.stringify(jsonResult.geojson, null, 2));
    setCopiedJson(true);
    setTimeout(() => setCopiedJson(false), 2000);
  };

  if (!isOpen) return null;

  return (
    <div className="modal-backdrop-custom" onClick={onClose} role="dialog" aria-modal="true">
      <div className="official-map-modal official-map-modal-wide" onClick={(e) => e.stopPropagation()}>
        {/* Header */}
        <div className="official-map-header">
          <div className="official-map-header-left">
            <div className="official-map-icon-box">
              <Map size={20} className="text-forest" />
            </div>
            <div>
              <h3 className="official-map-title">
                Generator Output ({kecamatanList.length || 80} Kecamatan)
              </h3>
              <p className="official-map-subtitle">
                {INSTITUTION_NAME} &bull; Periode: <strong>{periodLabel}</strong> ({periodId})
              </p>
            </div>
          </div>

          <div className="flex-align gap-2">
            <button
              type="button"
              className="btn-apply-recommendation-clean"
              onClick={handleApplyAllRecommendations}
              title="Reset seluruh 80 kecamatan ke rekomendasi awal DSS-PIK"
              disabled={loadingRecs}
            >
              <Sparkles size={13} />
              <span>Reset Rekomendasi DSS</span>
            </button>
            <button
              type="button"
              className="btn-close-compact"
              onClick={onClose}
              title="Tutup jendela"
            >
              <X size={18} />
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="official-map-body-compact" ref={bodyScrollRef}>
          {/* Dynamic Kab/Kota Tabs (80 official kecamatan) */}
          <div className="kabkot-nav-tabs">
            {kabkotTabs.map((tab) => {
              const isConfirmed = tab.id !== 'ALL' && confirmedKabkot[tab.id];
              return (
                <button
                  key={tab.id}
                  type="button"
                  className={`kabkot-tab-btn ${activeKabkotTab === tab.id ? 'active' : ''} ${isConfirmed ? 'confirmed' : ''}`}
                  onClick={() => setActiveKabkotTab(tab.id)}
                >
                  <span>{tab.name}</span>
                  <span className="tab-count-badge">{tab.count}</span>
                  {isConfirmed && (
                    <span className="tab-confirm-check" title="Wilayah ini telah dikonfirmasi">
                      <Check size={12} />
                    </span>
                  )}
                </button>
              );
            })}
          </div>

          {/* Confirmation Strip per Kab/Kota */}
          {activeKabkotTab !== 'ALL' && (
            <div className={`kabkot-confirm-banner ${confirmedKabkot[activeKabkotTab] ? 'status-confirmed' : 'status-unconfirmed'}`}>
              <div className="confirm-banner-left">
                {confirmedKabkot[activeKabkotTab] ? (
                  <>
                    <CheckCircle2 size={16} className="text-emerald shrink-0" />
                    <span>
                      Status <strong>{statusCounts.total} Kecamatan di {activeKabkotTab}</strong> telah <strong>DIKONFIRMASI</strong>.
                    </span>
                  </>
                ) : (
                  <>
                    <AlertCircle size={16} className="text-amber shrink-0" />
                    <span>
                      Periksa dan sesuaikan status kecamatan di <strong>{activeKabkotTab}</strong> bila diperlukan.
                    </span>
                  </>
                )}
              </div>
              <button
                type="button"
                className={`btn-confirm-kabkot ${confirmedKabkot[activeKabkotTab] ? 'btn-unconfirm' : ''}`}
                onClick={() => handleToggleConfirmKabkot(activeKabkotTab)}
              >
                {confirmedKabkot[activeKabkotTab] ? (
                  <>
                    <CheckSquare size={13} />
                    <span>Batal Konfirmasi</span>
                  </>
                ) : (
                  <>
                    <Check size={13} />
                    <span>Konfirmasi {activeKabkotTab}</span>
                  </>
                )}
              </button>
            </div>
          )}

          {/* Unified Filter, Search, and Bulk Set Bar */}
          <div className="unified-filter-action-bar">
            <div className="filter-pills-cluster">
              <button
                type="button"
                className={`compact-pill-btn ${filterStatus === 'ALL' ? 'active' : ''}`}
                onClick={() => setFilterStatus('ALL')}
              >
                Semua ({statusCounts.total})
              </button>
              <button
                type="button"
                className={`compact-pill-btn pill-waspada ${filterStatus === 'WASPADA' ? 'active' : ''}`}
                onClick={() => setFilterStatus('WASPADA')}
              >
                <span className="dot dot-waspada"></span>
                Waspada ({statusCounts.waspada})
              </button>
              <button
                type="button"
                className={`compact-pill-btn pill-siaga ${filterStatus === 'SIAGA' ? 'active' : ''}`}
                onClick={() => setFilterStatus('SIAGA')}
              >
                <span className="dot dot-siaga"></span>
                Siaga ({statusCounts.siaga})
              </button>
              <button
                type="button"
                className={`compact-pill-btn pill-awas ${filterStatus === 'AWAS' ? 'active' : ''}`}
                onClick={() => setFilterStatus('AWAS')}
              >
                <span className="dot dot-awas"></span>
                Awas ({statusCounts.awas})
              </button>
              <button
                type="button"
                className={`compact-pill-btn pill-aman ${filterStatus === 'AMAN' ? 'active' : ''}`}
                onClick={() => setFilterStatus('AMAN')}
              >
                <span className="dot dot-aman"></span>
                Aman ({statusCounts.aman})
              </button>
              <button
                type="button"
                className={`compact-pill-btn ${filterStatus === 'INSUFFICIENT_DATA' ? 'active' : ''}`}
                onClick={() => setFilterStatus('INSUFFICIENT_DATA')}
              >
                Data Kurang ({statusCounts.insufficient})
              </button>
            </div>

            <div className="compact-search-box">
              <Search size={13} className="compact-search-icon" />
              <input
                type="text"
                placeholder="Cari kecamatan..."
                value={searchTerm}
                onChange={(e) => setSearchTerm(e.target.value)}
                className="compact-search-input"
              />
              {searchTerm && (
                <button type="button" className="btn-clear-search-compact" onClick={() => setSearchTerm('')}>
                  &times;
                </button>
              )}
            </div>

            <div className="fast-bulk-set-box">
              <Layers size={13} className="text-forest" />
              <span className="fast-bulk-label">Set Semua:</span>
              <select
                value={bulkStatus}
                onChange={(e) => setBulkStatus(e.target.value)}
                className="fast-bulk-select"
              >
                <option value="AMAN">Aman (Hijau)</option>
                <option value="INSUFFICIENT_DATA">Data Tidak Cukup (Putih)</option>
                <option value="PDKM_WASPADA">PDKM - Waspada (Kuning)</option>
                <option value="PDKM_SIAGA">PDKM - Siaga (Oranye)</option>
                <option value="PDKM_AWAS">PDKM - Awas (Merah)</option>
                <option value="PDCHT_WASPADA">PDCHT - Waspada (Kuning)</option>
                <option value="PDCHT_SIAGA">PDCHT - Siaga (Oranye)</option>
                <option value="PDCHT_AWAS">PDCHT - Awas (Merah)</option>
              </select>
              <button
                type="button"
                className="btn-apply-fast-bulk"
                onClick={handleBulkApply}
                title={`Terapkan status terpilih ke seluruh kecamatan di tab ${activeKabkotTab}`}
              >
                Terapkan
              </button>
            </div>
          </div>

          {/* 80 Official Kecamatan List */}
          <div className="streamlined-kecamatan-list">
            {loadingRecs ? (
              <div className="empty-kecamatan-notice">
                <Loader2 size={16} className="spin text-emerald-700" />
                <span>Memuat daftar 80 kecamatan &amp; rekomendasi DSS-PIK...</span>
              </div>
            ) : filteredKecamatanList.length === 0 ? (
              <div className="empty-kecamatan-notice">
                <Info size={16} className="text-slate-400" />
                <span>Tidak ada kecamatan yang cocok dengan kriteria filter saat ini.</span>
              </div>
            ) : (
              filteredKecamatanList.map((item) => {
                const dec = decisions[item.id] || { warningType: 'NONE', classification: 'INSUFFICIENT_DATA' };
                const recObj = kecamatanRecMap[item.id];
                const pdkmRec = recObj?.pdkm?.recommended_level || 'INSUFFICIENT_DATA';
                const pdchtRec = recObj?.pdcht?.recommended_level || 'INSUFFICIENT_DATA';
                const stnCount = recObj?.stations_count || 0;
                const isOverride = checkKecamatanOverride(item.id);

                const currentUnifiedVal = dec.warningType === 'NONE' || !dec.warningType
                  ? (dec.classification === 'INSUFFICIENT_DATA' ? 'INSUFFICIENT_DATA' : 'AMAN')
                  : `${dec.warningType}_${dec.classification}`;

                return (
                  <div key={item.id} className="streamlined-kecamatan-row">
                    <div className="streamlined-info-side">
                      <div className="streamlined-name-line">
                        <span className="kecamatan-name-text">{item.name}</span>
                        {activeKabkotTab === 'ALL' && (
                          <span className="kecamatan-kabkot-pill">{item.kabkot}</span>
                        )}
                        {isOverride && (
                          <span className="pill-override-indicator" title="Status disesuaikan oleh forecaster">
                            Intervensi
                          </span>
                        )}
                      </div>
                      <div className="streamlined-meta-line">
                        <span className="rec-hint-text">
                          Rekomendasi DSS: <strong className={`rec-tag-${pdkmRec.toLowerCase()}`}>PDKM {pdkmRec}</strong> &bull; <strong className={`rec-tag-${pdchtRec.toLowerCase()}`}>PDCHT {pdchtRec}</strong>
                        </span>
                        <span className="bullet-sep">&bull;</span>
                        <span className="pos-count-text">
                          {stnCount === 0 ? '0 Pos (Data Tidak Cukup)' : `${stnCount} Pos`}
                        </span>
                      </div>
                    </div>

                    <div className="streamlined-select-side">
                      <select
                        className={`streamlined-status-select status-style-${
                          dec.classification === 'INSUFFICIENT_DATA'
                            ? 'insufficient'
                            : dec.warningType === 'NONE'
                            ? 'aman'
                            : dec.classification.toLowerCase()
                        }`}
                        value={currentUnifiedVal}
                        onChange={(e) => handleQuickStatusSet(item.id, e.target.value)}
                      >
                        <option value="AMAN">AMAN (Tidak Ada Peringatan)</option>
                        <option value="INSUFFICIENT_DATA">DATA TIDAK CUKUP</option>
                        <optgroup label="PDKM (Kekeringan)">
                          <option value="PDKM_WASPADA">PDKM — WASPADA (Kuning)</option>
                          <option value="PDKM_SIAGA">PDKM — SIAGA (Oranye)</option>
                          <option value="PDKM_AWAS">PDKM — AWAS (Merah)</option>
                        </optgroup>
                        <optgroup label="PDCHT (Curah Hujan Tinggi)">
                          <option value="PDCHT_WASPADA">PDCHT — WASPADA (Kuning)</option>
                          <option value="PDCHT_SIAGA">PDCHT — SIAGA (Oranye)</option>
                          <option value="PDCHT_AWAS">PDCHT — AWAS (Merah)</option>
                        </optgroup>
                      </select>
                    </div>
                  </div>
                );
              })
            )}
          </div>

          {/* Optional Narrative & Notes */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5 mt-3 mb-2">
            <div>
              <label className="block text-[11px] font-bold text-slate-700 mb-1">
                Narasi Forecaster (opsional)
              </label>
              <input
                type="text"
                value={finalNarrative}
                onChange={(e) => setFinalNarrative(e.target.value)}
                placeholder={`Ringkasan peringatan dini ${periodLabel}...`}
                className="w-full rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-bold text-slate-700 mb-1">
                Catatan Perubahan (opsional)
              </label>
              <input
                type="text"
                value={changeNotes}
                onChange={(e) => setChangeNotes(e.target.value)}
                placeholder="Catatan intervensi atau penyesuaian..."
                className="w-full rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs"
              />
            </div>
          </div>

          {/* Error Messages */}
          {generateError && (
            <div className="map-error-banner">
              <AlertTriangle size={16} />
              <span>{generateError}</span>
            </div>
          )}
          {jsonError && (
            <div className="map-error-banner">
              <AlertTriangle size={16} />
              <span>{jsonError}</span>
            </div>
          )}

          {/* 3 Primary Output Functions: Generate PDKM | Generate PDCHT | Generate JSON */}
          <div className="dual-output-action-strip">
            <div className="dual-output-btn-group flex-wrap">
              <button
                type="button"
                className="btn-dual-generate-map btn-peta-pdkm"
                onClick={() => handleGenerateJpg('PDKM')}
                disabled={Boolean(generatingJpgHazard) || generatingJson || loadingRecs}
              >
                {generatingJpgHazard === 'PDKM' ? (
                  <>
                    <Loader2 size={15} className="spin" />
                    <span>Memproses PDKM...</span>
                  </>
                ) : (
                  <>
                    <Map size={15} />
                    <span>Generate PDKM</span>
                  </>
                )}
              </button>

              <button
                type="button"
                className="btn-dual-generate-map btn-peta-pdcht"
                onClick={() => handleGenerateJpg('PDCHT')}
                disabled={Boolean(generatingJpgHazard) || generatingJson || loadingRecs}
              >
                {generatingJpgHazard === 'PDCHT' ? (
                  <>
                    <Loader2 size={15} className="spin" />
                    <span>Memproses PDCHT...</span>
                  </>
                ) : (
                  <>
                    <Map size={15} />
                    <span>Generate PDCHT</span>
                  </>
                )}
              </button>

              <button
                type="button"
                className="btn-dual-generate-json"
                onClick={handleGenerateJson}
                disabled={Boolean(generatingJpgHazard) || generatingJson || loadingRecs}
              >
                {generatingJson ? (
                  <>
                    <Loader2 size={14} className="spin" />
                    <span>Memproses JSON...</span>
                  </>
                ) : (
                  <>
                    <Code2 size={14} />
                    <span>Generate JSON</span>
                  </>
                )}
              </button>
            </div>
          </div>

          {/* JPG Preview + Explicit Simpan Hasil Action (ONLY visible after JPG generated) */}
          {stagedJpgResult && (
            <div className="generated-map-result-card">
              <div className="result-card-header">
                <div className="flex-align gap-2">
                  <CheckCircle2 size={16} className="text-emerald" />
                  <span className="result-card-title">
                    Pratinjau Peta {stagedJpgResult.hazard_type} — {stagedJpgResult.period_label}
                  </span>
                </div>
                <div className="result-download-actions">
                  <button
                    type="button"
                    className="btn-scroll-top-banner"
                    onClick={handleScrollToTop}
                  >
                    <ArrowUp size={13} />
                    <span>Revisi</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => triggerAuthenticatedDownload(stagedJpgResult.download_url, stagedJpgResult.jpg_filename)}
                    className="btn-download-map btn-jpg"
                  >
                    <Download size={13} />
                    <span>Unduh JPG</span>
                  </button>
                  <button
                    type="button"
                    onClick={handleSaveGeneratedResult}
                    disabled={savingResult}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-700 hover:bg-emerald-800 text-white font-bold text-xs shadow-xs transition disabled:opacity-60"
                  >
                    {savingResult ? (
                      <>
                        <Loader2 size={13} className="spin" />
                        <span>Menyimpan...</span>
                      </>
                    ) : (
                      <>
                        <Save size={13} />
                        <span>Simpan Hasil</span>
                      </>
                    )}
                  </button>
                </div>
              </div>

              {saveError && (
                <div className="map-error-banner mx-3 mt-2">
                  <AlertTriangle size={15} />
                  <span>{saveError}</span>
                </div>
              )}

              {savedConfirmation?.snapshot && (
                <div className="mx-3 mt-2 rounded-lg border border-emerald-300 bg-emerald-50 px-3 py-2 text-xs text-emerald-900 flex items-center gap-2">
                  <CheckCircle2 size={15} className="text-emerald-700 shrink-0" />
                  <span>
                    <strong>{savedConfirmation.message}</strong> ({savedConfirmation.snapshot.saved_by} &bull; {savedConfirmation.snapshot.saved_at} WIB)
                  </span>
                </div>
              )}

              {stagedJpgBlobUrl && (
                <div className="result-preview-viewport">
                  <img
                    src={stagedJpgBlobUrl}
                    alt={`Pratinjau Peta ${stagedJpgResult.hazard_type}`}
                    className="result-preview-img"
                  />
                </div>
              )}

              <div className="result-meta-footer font-mono text-xs">
                <span>File: {stagedJpgResult.jpg_filename}</span>
                <span>Intervensi: {stagedJpgResult.interventions_count} kec.</span>
                <span>Status: {savedConfirmation?.snapshot ? `Tersimpan (FINAL v${savedConfirmation.snapshot.version_number})` : 'Belum disimpan'}</span>
              </div>
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="official-map-footer">
          <div className="footer-left-info">
            <ShieldCheck size={14} className="text-forest" />
            <span>Forecaster: <strong>{currentUser?.username || 'klimatkepri'}</strong></span>
          </div>

          <div className="footer-right-actions">
            <button
              type="button"
              className="btn-secondary-compact"
              onClick={onClose}
              disabled={Boolean(generatingJpgHazard) || generatingJson || savingResult}
            >
              Tutup
            </button>
          </div>
        </div>

        {/* Separate JSON Preview & Download Dialog */}
        {jsonPreviewOpen && jsonResult?.geojson && (
          <div className="json-preview-overlay" onClick={() => setJsonPreviewOpen(false)}>
            <div className="json-preview-modal" onClick={(e) => e.stopPropagation()}>
              <div className="json-preview-header">
                <div className="flex-align gap-2">
                  <FileCode size={18} className="text-forest" />
                  <div>
                    <h4 className="json-preview-title">
                      Output JSON {jsonResult.hazard_type} ({jsonResult.total_kecamatan || 80} Kecamatan)
                    </h4>
                    <span className="json-preview-subtitle">
                      Periode: <strong>{jsonResult.period_label}</strong> ({jsonResult.period_id})
                      {jsonResult.pdcht_resolution_mode ? ` • Resolusi: ${jsonResult.pdcht_resolution_mode}` : ''}
                      {' • Sumber: '}
                      <strong>
                        {jsonResult.is_final
                          ? `Hasil FINAL Tersimpan (${jsonResult.decision_source})`
                          : 'Preview Evaluasi Aktif (Belum Final)'}
                      </strong>
                    </span>
                  </div>
                </div>
                <button
                  type="button"
                  className="btn-close-compact"
                  onClick={() => setJsonPreviewOpen(false)}
                >
                  <X size={16} />
                </button>
              </div>
              <div className="json-code-viewport">
                <pre className="json-code-block font-mono text-xs">
                  {JSON.stringify(jsonResult.geojson, null, 2)}
                </pre>
              </div>
              <div className="json-preview-footer">
                <div className="flex-align gap-2">
                  <button type="button" className="btn-json-action" onClick={handleCopyJson}>
                    {copiedJson ? <Check size={13} className="text-emerald" /> : <Copy size={13} />}
                    <span>{copiedJson ? 'Disalin' : 'Salin JSON'}</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => triggerJsonObjectDownload(jsonResult.geojson, jsonResult.filename)}
                    className="btn-json-action"
                  >
                    <Download size={13} />
                    <span>Unduh JSON ({jsonResult.filename})</span>
                  </button>
                </div>
                <button type="button" className="btn-secondary-compact" onClick={() => setJsonPreviewOpen(false)}>
                  Tutup
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
