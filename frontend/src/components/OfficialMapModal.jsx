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
  Save,
  Table2,
  FileText,
  History,
  RotateCcw,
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

  // Saved historical snapshot for this period (allows loading previous saved decisions for fast revision)
  const [savedHistoricalData, setSavedHistoricalData] = useState(null);
  const [loadingSavedMaps, setLoadingSavedMaps] = useState(false);
  const [savedLoadedNotice, setSavedLoadedNotice] = useState('');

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

  // Active recommendation preset ('PDKM' | 'PDCHT' | 'AMAN') — inherits dashboard activeHazardTab on open
  const [activeRecPreset, setActiveRecPreset] = useState(activeHazardTab === 'PDCHT' ? 'PDCHT' : 'PDKM');

  // 1 & 2. Staged JPG Generation State (Generate PDKM / Generate PDCHT -> JPG only, NOT saved)
  const [generatingJpgHazard, setGeneratingJpgHazard] = useState(null); // 'PDKM' | 'PDCHT' | null
  const [generateError, setGenerateError] = useState(null);
  const [stagedJpgResult, setStagedJpgResult] = useState(null);
  const [stagedJpgBlobUrl, setStagedJpgBlobUrl] = useState(null);

  // Direct-Save AMAN Mode (No JPG Map Required)
  const [amanDirectMode, setAmanDirectMode] = useState(false);

  // Explicit Save State (Simpan Hasil — available after JPG preview OR direct AMAN)
  const [savingResult, setSavingResult] = useState(false);
  const [saveError, setSaveError] = useState(null);
  const [savedConfirmation, setSavedConfirmation] = useState(null);

  // 3. Context-Aware Generate JSON State (follows live activeHazardTab + pdchtResolution; NO dropdown)
  const [generatingJson, setGeneratingJson] = useState(false);
  const [jsonError, setJsonError] = useState(null);
  const [jsonResult, setJsonResult] = useState(null);
  const [jsonPreviewOpen, setJsonPreviewOpen] = useState(false);
  const [copiedJson, setCopiedJson] = useState(false);

  // 4. Official BMKG Bulletin Status Table (.docx + Rich Preview & Copy for Word)
  const [generatingTable, setGeneratingTable] = useState(false);
  const [downloadingDocx, setDownloadingDocx] = useState(false);
  const [tableError, setTableError] = useState(null);
  const [tableResult, setTableResult] = useState(null);
  const [tablePreviewOpen, setTablePreviewOpen] = useState(false);
  const [copiedTable, setCopiedTable] = useState(false);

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
        if (tablePreviewOpen) {
          setTablePreviewOpen(false);
        } else if (jsonPreviewOpen) {
          setJsonPreviewOpen(false);
        } else {
          onClose();
        }
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isOpen, jsonPreviewOpen, tablePreviewOpen, onClose]);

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

  // Helper: direct browser JSON download from memory (SIH3 v1.0.0 ~207 KB pretty JSON by default; compact mode for GIS GeoJSON)
  const triggerJsonObjectDownload = useCallback((jsonObj, filename, { pretty = true } = {}) => {
    const serialized = pretty ? JSON.stringify(jsonObj, null, 2) : JSON.stringify(jsonObj);
    const blob = new Blob([serialized], {
      type: pretty ? 'application/json;charset=utf-8' : 'application/geo+json;charset=utf-8',
    });
    const objUrl = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = objUrl;
    a.download = filename || 'PERINGATAN_DINI_KEPRI.json';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(objUrl), 2500);
  }, []);

  // Subtle secondary GIS export (compact < 0.7 MB polygon-fill-only GeoJSON for QGIS/WebGIS)
  const handleDownloadGisGeojson = useCallback(async () => {
    if (!periodId) return;
    const hz = activeHazardTab === 'PDCHT' ? 'PDCHT' : (activeHazardTab === 'AMAN' ? 'AMAN' : 'PDKM');
    try {
      const url = API_ENDPOINTS.SIH3_WEBGIS_GEOJSON(periodId, hz);
      const res = await authFetch(url);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const rawText = await res.text();
      const blob = new Blob([rawText], { type: 'application/geo+json;charset=utf-8' });
      const objUrl = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = objUrl;
      a.download = `Output_GIS_${hz}_${periodId}.geojson`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(objUrl), 2500);
    } catch (err) {
      alert(`Gagal mengunduh GeoJSON GIS: ${err.message}`);
    }
  }, [periodId, activeHazardTab]);

  const buildDecisionsForMode = useCallback((recData, mode = 'PDKM') => {
    const init = {};
    const targetMode = String(mode || 'PDKM').toUpperCase();
    (recData?.kecamatan || []).forEach((recObj) => {
      if (targetMode === 'AMAN') {
        init[recObj.kecamatan_id] = { warningType: 'NONE', classification: 'AMAN', overrideReason: '' };
        return;
      }
      const hazardKey = targetMode === 'PDCHT' ? 'pdcht' : 'pdkm';
      const recLvl = String(recObj?.[hazardKey]?.recommended_level || 'INSUFFICIENT_DATA').toUpperCase();
      if (['WASPADA', 'SIAGA', 'AWAS'].includes(recLvl)) {
        init[recObj.kecamatan_id] = { warningType: targetMode, classification: recLvl, overrideReason: '' };
      } else if (recLvl === 'INSUFFICIENT_DATA') {
        init[recObj.kecamatan_id] = { warningType: 'NONE', classification: 'INSUFFICIENT_DATA', overrideReason: '' };
      } else {
        init[recObj.kecamatan_id] = { warningType: 'NONE', classification: 'AMAN', overrideReason: '' };
      }
    });
    return init;
  }, []);

  // Load 80 official kecamatan DSS recommendations (PDCHT strictly DASARIAN)
  const fetchRecommendations = useCallback(async (initialPreset = 'PDKM') => {
    if (!periodId) return;
    setLoadingRecs(true);
    try {
      const res = await authFetch(
        API_ENDPOINTS.KECAMATAN_WARNINGS_RECOMMENDATIONS(periodId, 50.0, 'DASARIAN')
      );
      if (res.ok) {
        const recData = await res.json();
        setKecamatanRecs(recData);
        setDecisions(buildDecisionsForMode(recData, initialPreset));
      }
    } catch (err) {
      console.warn('Gagal memuat rekomendasi 80 kecamatan:', err);
    } finally {
      setLoadingRecs(false);
    }
  }, [periodId, buildDecisionsForMode]);

  // Fetch previously saved FINAL snapshot for this period (PDKM / PDCHT / AMAN)
  const fetchSavedSnapshotForPeriod = useCallback(async () => {
    if (!periodId) return;
    setLoadingSavedMaps(true);
    try {
      const res = await authFetch(API_ENDPOINTS.GENERATOR_OUTPUT_HISTORICAL_MAP(periodId));
      if (res.ok) {
        const data = await res.json();
        setSavedHistoricalData(data);
      } else {
        setSavedHistoricalData(null);
      }
    } catch (err) {
      console.warn('Gagal memuat hasil simpanan sebelumnya:', err);
      setSavedHistoricalData(null);
    } finally {
      setLoadingSavedMaps(false);
    }
  }, [periodId]);

  useEffect(() => {
    if (isOpen) {
      const inheritedHazard = activeHazardTab === 'PDCHT' ? 'PDCHT' : 'PDKM';
      setActiveRecPreset(inheritedHazard);
      setStagedJpgResult(null);
      setAmanDirectMode(false);
      setGenerateError(null);
      setSaveError(null);
      setSavedConfirmation(null);
      setSavedLoadedNotice('');
      setJsonResult(null);
      setJsonError(null);
      setTableResult(null);
      setTableError(null);
      setTablePreviewOpen(false);
      setConfirmedKabkot({});
      setManualEditedIds(new Set());
      setFinalNarrative('');
      setChangeNotes('');
      fetchRecommendations(inheritedHazard);
      fetchSavedSnapshotForPeriod();
    }
  }, [isOpen, periodId, activeHazardTab, fetchRecommendations, fetchSavedSnapshotForPeriod]);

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

  const handleApplyRecommendationPreset = (presetMode) => {
    const mode = String(presetMode || 'PDKM').toUpperCase();
    setActiveRecPreset(mode);
    setAmanDirectMode(false);
    setSavedConfirmation(null);
    setSavedLoadedNotice('');
    setSaveError(null);
    if (kecamatanRecs) {
      setDecisions(buildDecisionsForMode(kecamatanRecs, mode));
    } else if (mode === 'AMAN' && kecamatanList.length > 0) {
      const allAman = {};
      kecamatanList.forEach((k) => {
        allAman[k.id] = { warningType: 'NONE', classification: 'AMAN', overrideReason: '' };
      });
      setDecisions(allAman);
    }
    setManualEditedIds(new Set());
    setConfirmedKabkot({});
  };

  // Resolve the saved snapshot bundle matching the active hazard preset (or fallback to latest saved hazard)
  const activeSavedBundle = useMemo(() => {
    const maps = savedHistoricalData?.maps || {};
    const targetHz = activeRecPreset === 'PDCHT' ? 'PDCHT' : 'PDKM';
    if (maps[targetHz]) return { hazardKey: targetHz, ...maps[targetHz] };
    if (maps.AMAN) return { hazardKey: 'AMAN', ...maps.AMAN };
    const latestHz = savedHistoricalData?.latest_hazard;
    if (latestHz && maps[latestHz]) return { hazardKey: latestHz, ...maps[latestHz] };
    return null;
  }, [savedHistoricalData, activeRecPreset]);

  // Map kecamatan_id -> saved status + whether it differs from the DSS recommendation
  const savedStatusMap = useMemo(() => {
    const out = {};
    if (!activeSavedBundle || !Array.isArray(activeSavedBundle.kecamatan_statuses)) return out;
    const savedHz = String(activeSavedBundle.hazardKey || 'PDKM').toUpperCase();
    const recKey = savedHz === 'PDCHT' ? 'pdcht' : 'pdkm';
    activeSavedBundle.kecamatan_statuses.forEach((st) => {
      const kid = st.kecamatan_id;
      if (!kid) return;
      const lvl = String(st.warning_level || 'AMAN').toUpperCase();
      const recObj = kecamatanRecMap[kid];
      const recLvl = String(recObj?.[recKey]?.recommended_level || 'INSUFFICIENT_DATA').toUpperCase();
      const normalizedRec = ['WASPADA', 'SIAGA', 'AWAS'].includes(recLvl)
        ? recLvl
        : (recLvl === 'INSUFFICIENT_DATA' ? 'INSUFFICIENT_DATA' : 'AMAN');
      const differsFromRec = Boolean(recObj) && lvl !== normalizedRec;
      out[kid] = {
        warningLevel: lvl,
        hazardType: ['WASPADA', 'SIAGA', 'AWAS'].includes(lvl) && (savedHz === 'PDKM' || savedHz === 'PDCHT')
          ? savedHz
          : 'NONE',
        displayLabel:
          ['WASPADA', 'SIAGA', 'AWAS'].includes(lvl) && (savedHz === 'PDKM' || savedHz === 'PDCHT')
            ? `${savedHz} ${lvl}`
            : lvl,
        overrideReason: st.override_reason || '',
        differsFromRec,
      };
    });
    return out;
  }, [activeSavedBundle, kecamatanRecMap]);

  const savedDiffCount = useMemo(
    () => Object.values(savedStatusMap).filter((v) => v.differsFromRec).length,
    [savedStatusMap]
  );

  // Load previously saved 80-kecamatan decisions + narrative into editor for fast revision
  const handleLoadSavedDecisions = () => {
    if (!activeSavedBundle) return;
    const savedHz = String(activeSavedBundle.hazardKey || 'PDKM').toUpperCase();
    if (savedHz === 'PDKM' || savedHz === 'PDCHT') {
      setActiveRecPreset(savedHz);
    }
    const nextDecisions = {};
    const nextEdited = new Set();
    kecamatanList.forEach((item) => {
      const saved = savedStatusMap[item.id];
      if (saved) {
        nextDecisions[item.id] = {
          warningType: saved.hazardType,
          classification: saved.warningLevel,
          overrideReason: saved.overrideReason || '',
        };
        if (saved.differsFromRec) {
          nextEdited.add(item.id);
        }
      } else {
        nextDecisions[item.id] = decisions[item.id] || {
          warningType: 'NONE',
          classification: 'AMAN',
          overrideReason: '',
        };
      }
    });
    setDecisions(nextDecisions);
    setManualEditedIds(nextEdited);
    setAmanDirectMode(savedHz === 'AMAN');
    setSavedConfirmation(null);
    setSaveError(null);
    if (activeSavedBundle.snapshot?.final_narrative) {
      setFinalNarrative(activeSavedBundle.snapshot.final_narrative);
    }
    if (activeSavedBundle.snapshot?.change_notes) {
      setChangeNotes(activeSavedBundle.snapshot.change_notes);
    }
    const verNum = activeSavedBundle.snapshot?.version_number || 1;
    setSavedLoadedNotice(
      `Hasil simpanan ${savedHz} v${verNum} telah dimuat (${savedDiffCount} kecamatan berbeda dari rekomendasi DSS). Silakan revisi yang diperlukan lalu klik Generate & Simpan Hasil.`
    );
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
        if (filterStatus === 'DIFF_FROM_REC') {
          return checkKecamatanOverride(item.id) || Boolean(savedStatusMap[item.id]?.differsFromRec);
        }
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
  }, [kecamatanList, activeKabkotTab, searchTerm, filterStatus, decisions, checkKecamatanOverride, savedStatusMap]);

  const statusCounts = useMemo(() => {
    let waspada = 0;
    let siaga = 0;
    let awas = 0;
    let aman = 0;
    let insufficient = 0;
    let diffFromRec = 0;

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
      if (checkKecamatanOverride(item.id) || Boolean(savedStatusMap[item.id]?.differsFromRec)) {
        diffFromRec++;
      }
    });

    return { waspada, siaga, awas, aman, insufficient, diffFromRec, total: targetList.length };
  }, [kecamatanList, decisions, activeKabkotTab, checkKecamatanOverride, savedStatusMap]);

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
    setAmanDirectMode(false);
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

  // ACTION 1A: Generate AMAN (No JPG Map Required — Direct Save Ready)
  const handleGenerateAman = () => {
    if (kecamatanList.length === 0) {
      setGenerateError('Daftar 80 kecamatan resmi belum termuat.');
      return;
    }
    const allAman = {};
    kecamatanList.forEach((item) => {
      allAman[item.id] = { warningType: 'NONE', classification: 'AMAN', overrideReason: '' };
    });
    setDecisions(allAman);
    setActiveRecPreset('AMAN');
    setManualEditedIds(new Set());
    setGenerateError(null);
    setSaveError(null);
    setSavedConfirmation(null);
    setStagedJpgResult(null);
    if (stagedJpgBlobUrl) {
      URL.revokeObjectURL(stagedJpgBlobUrl);
      setStagedJpgBlobUrl(null);
    }
    setAmanDirectMode(true);
  };

  // EXPLICIT SAVE: Simpan Hasil (persists exact approved generation_id OR direct AMAN status as FINAL!)
  const handleSaveGeneratedResult = async () => {
    if ((!stagedJpgResult?.generation_id && !amanDirectMode) || savingResult) return;

    setSavingResult(true);
    setSaveError(null);
    try {
      const payloadBody = amanDirectMode
        ? {
            generation_id: null,
            hazard_type: 'AMAN',
            period_id: periodId,
            period_title: periodLabel,
            final_narrative: finalNarrative.trim() || undefined,
            change_notes: changeNotes.trim() || undefined,
          }
        : {
            generation_id: stagedJpgResult.generation_id,
            final_narrative: finalNarrative.trim() || undefined,
            change_notes: changeNotes.trim() || undefined,
          };

      const res = await authFetch(API_ENDPOINTS.GENERATOR_OUTPUT_SAVE, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payloadBody),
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

  // Resolve target hazard for bulletin table generation from current modal working state
  const resolveTableHazardType = useCallback(() => {
    if (amanDirectMode) return 'AMAN';
    if (stagedJpgResult?.hazard_type) return stagedJpgResult.hazard_type;
    let pdkmWarn = 0;
    let pdchtWarn = 0;
    Object.values(decisions).forEach((d) => {
      if (d && ['WASPADA', 'SIAGA', 'AWAS'].includes(String(d.classification || '').toUpperCase())) {
        if (d.warningType === 'PDCHT') pdchtWarn += 1;
        else if (d.warningType === 'PDKM') pdkmWarn += 1;
      }
    });
    if (pdchtWarn > 0 && pdkmWarn === 0) return 'PDCHT';
    if (pdkmWarn > 0 && pdchtWarn === 0) return 'PDKM';
    if (activeRecPreset === 'AMAN' && pdkmWarn === 0 && pdchtWarn === 0) return 'AMAN';
    if (activeRecPreset === 'PDCHT' || activeRecPreset === 'PDKM') return activeRecPreset;
    return activeHazardTab === 'PDCHT' ? 'PDCHT' : 'PDKM';
  }, [amanDirectMode, stagedJpgResult, decisions, activeRecPreset, activeHazardTab]);

  // ACTION 4: Generate Official BMKG Bulletin Status Table (preview + .docx + copy for Word)
  const handleGenerateTable = async () => {
    if (kecamatanList.length === 0) {
      setTableError('Daftar 80 kecamatan resmi belum termuat.');
      return;
    }
    const targetHazard = resolveTableHazardType();
    setGeneratingTable(true);
    setTableError(null);
    try {
      const { kecamatanDecisionsMap } = buildKecamatanDecisionsPayload();
      const res = await authFetch(API_ENDPOINTS.GENERATOR_OUTPUT_GENERATE_TABLE, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          period_id: periodId,
          hazard_type: targetHazard,
          period_title: periodLabel,
          kecamatan_decisions: kecamatanDecisionsMap,
          response_format: 'json',
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `Gagal menghasilkan tabel status (HTTP ${res.status})`);
      }
      setTableResult(data);
      setTablePreviewOpen(true);
    } catch (err) {
      console.error('Generate bulletin table error:', err);
      setTableError(err.message || 'Gagal menghasilkan tabel status buletin.');
    } finally {
      setGeneratingTable(false);
    }
  };

  const handleDownloadBulletinDocx = async () => {
    if (!tableResult || downloadingDocx) return;
    setDownloadingDocx(true);
    try {
      const { kecamatanDecisionsMap } = buildKecamatanDecisionsPayload();
      const res = await authFetch(API_ENDPOINTS.GENERATOR_OUTPUT_GENERATE_TABLE, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          period_id: periodId,
          hazard_type: tableResult.hazard_type,
          period_title: periodLabel,
          kecamatan_decisions: kecamatanDecisionsMap,
          response_format: 'docx',
        }),
      });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.detail || `Gagal mengunduh .docx (HTTP ${res.status})`);
      }
      const blob = await res.blob();
      const objUrl = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = objUrl;
      a.download = tableResult.filename || `Tabel_Status_${tableResult.hazard_type}_${periodId}.docx`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(objUrl), 2500);
    } catch (err) {
      alert(`Gagal mengunduh file Word (.docx): ${err.message}`);
    } finally {
      setDownloadingDocx(false);
    }
  };

  const handleCopyBulletinTableForWord = async () => {
    if (!tableResult?.html_table) return;
    const plainLines = [
      tableResult.heading,
      tableResult.intro,
      '',
      tableResult.table_title,
      `Waspada:\n${(tableResult.columns?.WASPADA || []).join('\n') || '-'}`,
      `Siaga:\n${(tableResult.columns?.SIAGA || []).join('\n') || '-'}`,
      `Awas:\n${(tableResult.columns?.AWAS || []).join('\n') || '-'}`,
    ].join('\n');

    try {
      if (typeof ClipboardItem !== 'undefined' && navigator.clipboard?.write) {
        const htmlBlob = new Blob([tableResult.html_table], { type: 'text/html' });
        const textBlob = new Blob([plainLines], { type: 'text/plain' });
        await navigator.clipboard.write([
          new ClipboardItem({ 'text/html': htmlBlob, 'text/plain': textBlob }),
        ]);
      } else {
        await navigator.clipboard.writeText(plainLines);
      }
      setCopiedTable(true);
      setTimeout(() => setCopiedTable(false), 2200);
    } catch {
      try {
        await navigator.clipboard.writeText(plainLines);
        setCopiedTable(true);
        setTimeout(() => setCopiedTable(false), 2200);
      } catch (err) {
        alert(`Gagal menyalin tabel ke clipboard: ${err.message}`);
      }
    }
  };

  // ACTION 3: Context-Aware Generate JSON (follows live Peringatan Dini activeHazardTab + pdchtResolution; NO dropdown!)
  const handleGenerateJson = async () => {
    const contextHazard =
      activeHazardTab === 'AMAN'
        ? 'AMAN'
        : activeHazardTab === 'PDCHT'
          ? 'PDCHT'
          : 'PDKM';
    const contextPdchtResolution = contextHazard === 'PDCHT' ? (pdchtResolution || 'DASARIAN') : 'DASARIAN';

    setGeneratingJson(true);
    setJsonError(null);
    try {
      // Only pass explicitly edited kecamatan overrides so backend evaluates the exact live context
      // (PDKM, PDCHT Dasarian, PDCHT Bulanan, PDCHT Dasarian+Bulanan, or AMAN) without stale overwrite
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
        throw new Error(data.detail || `Gagal menghasilkan JSON SIH3 ${contextHazard} (HTTP ${res.status})`);
      }
      setJsonResult(data);
      setJsonPreviewOpen(true);
    } catch (err) {
      console.error('Generate JSON error:', err);
      setJsonError(err.message || `Gagal menghasilkan JSON SIH3 ${contextHazard}.`);
    } finally {
      setGeneratingJson(false);
    }
  };

  const handleCopyJson = () => {
    const sih3Doc = jsonResult?.sih3_json || jsonResult?.payload;
    if (!sih3Doc) return;
    navigator.clipboard.writeText(JSON.stringify(sih3Doc, null, 2));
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

          <div className="official-map-header-actions">
            <div className="official-rec-segmented ds-segmented inline-flex items-center rounded-md border border-slate-200 bg-slate-100 p-0.5 gap-0.5 shrink-0" role="group" aria-label="Pilih Rekomendasi Awal">
              <button
                type="button"
                className={`official-rec-btn official-rec-pdkm ds-segmented-btn px-2.5 py-1 rounded-[5px] text-[11px] font-semibold transition-colors inline-flex items-center gap-1 whitespace-nowrap ${
                  activeRecPreset === 'PDKM'
                    ? 'active bg-[#b45309] text-white'
                    : 'text-slate-700 hover:bg-white'
                }`}
                onClick={() => handleApplyRecommendationPreset('PDKM')}
                title="Muat rekomendasi awal DSS PDKM untuk seluruh 80 kecamatan"
                disabled={loadingRecs}
              >
                <Sparkles size={12} />
                <span>Rekomendasi PDKM</span>
              </button>
              <button
                type="button"
                className={`official-rec-btn official-rec-pdcht ds-segmented-btn px-2.5 py-1 rounded-[5px] text-[11px] font-semibold transition-colors inline-flex items-center gap-1 whitespace-nowrap ${
                  activeRecPreset === 'PDCHT'
                    ? 'active bg-[#1d4ed8] text-white'
                    : 'text-slate-700 hover:bg-white'
                }`}
                onClick={() => handleApplyRecommendationPreset('PDCHT')}
                title="Muat rekomendasi awal DSS PDCHT untuk seluruh 80 kecamatan"
                disabled={loadingRecs}
              >
                <Sparkles size={12} />
                <span>Rekomendasi PDCHT</span>
              </button>
            </div>
            <button
              type="button"
              className="btn-close-compact shrink-0"
              onClick={onClose}
              title="Tutup jendela"
              aria-label="Tutup jendela"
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
                      Tinjau status kecamatan di <strong>{activeKabkotTab}</strong>.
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

          {/* Saved Snapshot Banner (Load Previous Saved Decisions for Fast Revision) */}
          <div className={`saved-revision-banner ${activeSavedBundle ? 'has-saved' : 'no-saved'}`}>
            <div className="saved-revision-left">
              <History size={15} className="shrink-0" />
              {loadingSavedMaps ? (
                <span>Memeriksa hasil simpanan sebelumnya untuk periode {periodId}...</span>
              ) : activeSavedBundle ? (
                <span>
                  Simpanan terakhir (<strong>{activeSavedBundle.hazardKey} v{activeSavedBundle.snapshot?.version_number || 1}</strong>
                  {activeSavedBundle.snapshot?.saved_at ? ` • ${String(activeSavedBundle.snapshot.saved_at).replace('T', ' ').slice(0, 16)}` : ''}
                  {activeSavedBundle.snapshot?.saved_by ? ` • ${activeSavedBundle.snapshot.saved_by}` : ''}
                  ): <strong>{savedDiffCount}</strong> kecamatan berbeda dari rekomendasi DSS.
                </span>
              ) : (
                <span>Belum ada hasil simpanan sebelumnya untuk periode {periodId}.</span>
              )}
            </div>
            {activeSavedBundle && (
              <div className="saved-revision-actions">
                <button
                  type="button"
                  className="btn-load-saved-snapshot"
                  onClick={handleLoadSavedDecisions}
                  disabled={loadingRecs}
                  title="Muat status 80 kecamatan dari hasil simpanan terakhir untuk revisi cepat"
                >
                  <History size={13} />
                  <span>Muat Hasil Simpanan</span>
                </button>
                <button
                  type="button"
                  className="btn-reset-to-rec"
                  onClick={() => handleApplyRecommendationPreset(activeRecPreset)}
                  disabled={loadingRecs}
                  title="Kembalikan status 80 kecamatan ke rekomendasi asli DSS-PIK"
                >
                  <RotateCcw size={13} />
                  <span>Reset ke Rekomendasi</span>
                </button>
              </div>
            )}
          </div>

          {savedLoadedNotice && (
            <div className="saved-loaded-toast">
              <CheckCircle2 size={14} className="shrink-0" />
              <span>{savedLoadedNotice}</span>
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
                className={`compact-pill-btn pill-diff-rec ${filterStatus === 'DIFF_FROM_REC' ? 'active' : ''}`}
                onClick={() => setFilterStatus('DIFF_FROM_REC')}
                title="Tampilkan hanya kecamatan yang statusnya berbeda dari rekomendasi sistem (intervensi / simpanan sebelumnya)"
              >
                Berbeda dari Rekomendasi ({statusCounts.diffFromRec})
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
                const hasMatGrid = Boolean(recObj?.has_mat_grid || recObj?.pdcht?.basis_label || recObj?.pdkm?.basis_label);
                const pdkmBasisLabel = recObj?.pdkm?.basis_label || '';
                const pdchtBasisLabel = recObj?.pdcht?.basis_label || '';
                const activeBasisNote =
                  activeRecPreset === 'PDCHT'
                    ? (pdchtBasisLabel || pdkmBasisLabel)
                    : (pdkmBasisLabel || pdchtBasisLabel);
                const isOverride = checkKecamatanOverride(item.id);
                const savedInfo = savedStatusMap[item.id] || null;

                const currentUnifiedVal = dec.warningType === 'NONE' || !dec.warningType
                  ? (dec.classification === 'INSUFFICIENT_DATA' ? 'INSUFFICIENT_DATA' : 'AMAN')
                  : `${dec.warningType}_${dec.classification}`;

                return (
                  <div
                    key={item.id}
                    className={`streamlined-kecamatan-row ${savedInfo?.differsFromRec ? 'row-saved-diff' : ''}`}
                  >
                    <div className="streamlined-info-side">
                      <div className="streamlined-name-line">
                        <span className="kecamatan-name-text">{item.name}</span>
                        {activeKabkotTab === 'ALL' && (
                          <span className="kecamatan-kabkot-pill">{item.kabkot}</span>
                        )}
                        {savedInfo && (
                          <span
                            className={`pill-saved-status ${savedInfo.differsFromRec ? 'saved-diff' : 'saved-match'}`}
                            title={
                              savedInfo.differsFromRec
                                ? 'Status pada simpanan sebelumnya berbeda dari rekomendasi DSS'
                                : 'Status pada simpanan sebelumnya sesuai rekomendasi DSS'
                            }
                          >
                            Tersimpan: {savedInfo.displayLabel}
                          </span>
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
                          {stnCount === 0
                            ? (hasMatGrid ? '0 Pos (Grid ECMWF .mat)' : '0 Pos (Data Tidak Cukup)')
                            : `${stnCount} Pos`}
                        </span>
                      </div>
                      {activeBasisNote && (
                        <div className="kecamatan-grid-basis-line" title={activeBasisNote}>
                          {activeBasisNote}
                        </div>
                      )}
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
          {tableError && (
            <div className="map-error-banner">
              <AlertTriangle size={16} />
              <span>{tableError}</span>
            </div>
          )}

          {/* Clear Two-Zone Action Bar: Kiri (Keputusan & Peta Final) | Kanan (Ekspor Dokumen) */}
          <div className="dual-output-action-strip official-two-zone-bar">
            <div className="official-action-zone official-zone-decision">
              <span className="official-zone-label">Keputusan &amp; Peta Final</span>
              <div className="dual-output-btn-group flex-wrap">
                <button
                  type="button"
                  className={
                    activeRecPreset === 'PDCHT'
                      ? 'btn-official-secondary-hz btn-hz-pdkm'
                      : 'btn-official-primary-action ds-btn-primary'
                  }
                  onClick={() => handleGenerateJpg('PDKM')}
                  disabled={Boolean(generatingJpgHazard) || generatingJson || generatingTable || loadingRecs}
                >
                  {generatingJpgHazard === 'PDKM' ? (
                    <>
                      <Loader2 size={14} className="spin" />
                      <span>Memproses PDKM...</span>
                    </>
                  ) : (
                    <>
                      <Map size={14} />
                      <span>Generate PDKM</span>
                    </>
                  )}
                </button>

                <button
                  type="button"
                  className={
                    activeRecPreset === 'PDCHT'
                      ? 'btn-official-primary-action ds-btn-primary'
                      : 'btn-official-secondary-hz btn-hz-pdcht'
                  }
                  onClick={() => handleGenerateJpg('PDCHT')}
                  disabled={Boolean(generatingJpgHazard) || generatingJson || generatingTable || loadingRecs}
                >
                  {generatingJpgHazard === 'PDCHT' ? (
                    <>
                      <Loader2 size={14} className="spin" />
                      <span>Memproses PDCHT...</span>
                    </>
                  ) : (
                    <>
                      <Map size={14} />
                      <span>Generate PDCHT</span>
                    </>
                  )}
                </button>

                <button
                  type="button"
                  className="btn-official-secondary-hz btn-hz-aman"
                  onClick={handleGenerateAman}
                  disabled={Boolean(generatingJpgHazard) || generatingJson || generatingTable || loadingRecs}
                  title="Tetapkan seluruh 80 kecamatan berstatus AMAN tanpa membuat peta JPG"
                >
                  <CheckCircle2 size={14} />
                  <span>Generate AMAN</span>
                </button>
              </div>
            </div>

            <div className="official-zone-divider" aria-hidden="true" />

            <div className="official-action-zone official-zone-export">
              <span className="official-zone-label">Ekspor Dokumen</span>
              <div className="dual-output-btn-group flex-wrap">
                <button
                  type="button"
                  className="btn-dual-generate-json"
                  onClick={handleGenerateJson}
                  disabled={Boolean(generatingJpgHazard) || generatingJson || generatingTable || loadingRecs}
                >
                  {generatingJson ? (
                    <>
                      <Loader2 size={14} className="spin" />
                      <span>Memproses JSON...</span>
                    </>
                  ) : (
                    <>
                      <Code2 size={14} />
                      <span>Generate JSON (SIH3)</span>
                    </>
                  )}
                </button>

                <button
                  type="button"
                  className="btn-dual-generate-json"
                  onClick={handleGenerateTable}
                  disabled={Boolean(generatingJpgHazard) || generatingJson || generatingTable || loadingRecs}
                  title="Buat tabel status peringatan dini resmi BMKG (.docx & salin ke Word)"
                >
                  {generatingTable ? (
                    <>
                      <Loader2 size={14} className="spin" />
                      <span>Memproses Tabel...</span>
                    </>
                  ) : (
                    <>
                      <Table2 size={14} />
                      <span>Generate Tabel (.docx)</span>
                    </>
                  )}
                </button>
              </div>
            </div>
          </div>

          {/* Direct-Save AMAN Confirmation Banner (No JPG Map Required) */}
          {amanDirectMode && (
            <div className="generated-map-result-card border-emerald-300 bg-emerald-50/70">
              <div className="result-card-header">
                <div className="flex-align gap-2">
                  <CheckCircle2 size={16} className="text-emerald-700 shrink-0" />
                  <span className="result-card-title text-emerald-950">
                    Konfirmasi Status AMAN — {periodLabel}
                  </span>
                </div>
                <div className="result-download-actions">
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

              <div className="mx-3 my-2.5 rounded-lg border border-emerald-300 bg-emerald-100/70 px-3.5 py-2.5 text-xs text-emerald-950 flex items-center gap-2.5">
                <ShieldCheck size={16} className="text-emerald-700 shrink-0" />
                <span>
                  Status AMAN (Seluruh 80 Kecamatan) — tidak memerlukan peta peringatan. Anda dapat langsung menekan <strong>Simpan Hasil</strong> untuk membekukan Peta Final.
                </span>
              </div>

              {saveError && (
                <div className="map-error-banner mx-3 mb-2">
                  <AlertTriangle size={15} />
                  <span>{saveError}</span>
                </div>
              )}

              {savedConfirmation?.snapshot && (
                <div className="mx-3 mb-2.5 rounded-lg border border-emerald-400 bg-white px-3 py-2 text-xs text-emerald-900 flex items-center gap-2">
                  <CheckCircle2 size={15} className="text-emerald-700 shrink-0" />
                  <span>
                    <strong>{savedConfirmation.message}</strong> ({savedConfirmation.snapshot.saved_by} &bull; {savedConfirmation.snapshot.saved_at} WIB)
                  </span>
                </div>
              )}
            </div>
          )}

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
              disabled={Boolean(generatingJpgHazard) || generatingJson || generatingTable || savingResult}
            >
              Tutup
            </button>
          </div>
        </div>

        {/* Official BMKG Bulletin Status Table Preview & Export Dialog */}
        {tablePreviewOpen && tableResult && (
          <div className="json-preview-overlay" onClick={() => setTablePreviewOpen(false)}>
            <div className="json-preview-modal" style={{ maxWidth: '860px' }} onClick={(e) => e.stopPropagation()}>
              <div className="json-preview-header">
                <div className="flex-align gap-2">
                  <FileText size={18} className="text-forest" />
                  <div>
                    <h4 className="json-preview-title">
                      Pratinjau Tabel Buletin Resmi ({tableResult.hazard_type})
                    </h4>
                    <span className="json-preview-subtitle">
                      Periode: <strong>{tableResult.period_label}</strong> ({tableResult.period_id})
                      {' • '}Waspada: <strong>{tableResult.counts?.WASPADA || 0}</strong>
                      {' • '}Siaga: <strong>{tableResult.counts?.SIAGA || 0}</strong>
                      {' • '}Awas: <strong>{tableResult.counts?.AWAS || 0}</strong>
                    </span>
                  </div>
                </div>
                <button
                  type="button"
                  className="btn-close-compact"
                  onClick={() => setTablePreviewOpen(false)}
                >
                  <X size={16} />
                </button>
              </div>

              <div className="p-5 overflow-y-auto bg-white" style={{ maxHeight: '62vh', fontFamily: 'Arial, sans-serif', color: '#000000' }}>
                <p style={{ margin: '0 0 6px 0', fontWeight: 700, fontSize: '13px', color: '#000000' }}>
                  {tableResult.heading}
                </p>
                <p style={{ margin: '0 0 12px 0', fontSize: '12.5px', lineHeight: 1.5, color: '#000000', textAlign: 'justify' }}>
                  {tableResult.intro}
                </p>
                <p style={{ margin: '0 0 8px 0', fontWeight: 700, fontSize: '13px', textAlign: 'center', color: '#000000' }}>
                  {tableResult.table_title}
                </p>

                <table style={{ width: '100%', borderCollapse: 'collapse', border: '1px solid #000000', tableLayout: 'fixed', fontSize: '12px' }}>
                  <thead>
                    <tr>
                      <th style={{ width: '33.33%', backgroundColor: '#FFFF00', color: '#000000', fontWeight: 700, textAlign: 'center', border: '1px solid #000000', padding: '7px 8px' }}>
                        Waspada
                      </th>
                      <th style={{ width: '33.33%', backgroundColor: '#FFA500', color: '#000000', fontWeight: 700, textAlign: 'center', border: '1px solid #000000', padding: '7px 8px' }}>
                        Siaga
                      </th>
                      <th style={{ width: '33.33%', backgroundColor: '#FF0000', color: '#000000', fontWeight: 700, textAlign: 'center', border: '1px solid #000000', padding: '7px 8px' }}>
                        Awas
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      {(['WASPADA', 'SIAGA', 'AWAS']).map((lvlKey) => {
                        const lines = tableResult.columns?.[lvlKey] || [];
                        return (
                          <td
                            key={lvlKey}
                            style={{
                              width: '33.33%',
                              verticalAlign: 'top',
                              backgroundColor: '#FFFFFF',
                              color: '#000000',
                              border: '1px solid #000000',
                              padding: '8px 10px',
                              minHeight: '72px',
                              lineHeight: 1.45,
                            }}
                          >
                            {lines.length > 0 ? (
                              lines.map((ln, idx) => (
                                <div key={idx} style={{ marginBottom: idx < lines.length - 1 ? '4px' : 0 }}>
                                  {ln}
                                </div>
                              ))
                            ) : (
                              <span>&nbsp;</span>
                            )}
                          </td>
                        );
                      })}
                    </tr>
                  </tbody>
                </table>
              </div>

              <div className="json-preview-footer">
                <div className="flex-align gap-2 flex-wrap">
                  <button
                    type="button"
                    className="btn-json-action"
                    onClick={handleDownloadBulletinDocx}
                    disabled={downloadingDocx}
                  >
                    {downloadingDocx ? <Loader2 size={13} className="spin" /> : <Download size={13} />}
                    <span>{downloadingDocx ? 'Mengunduh...' : 'Unduh Tabel (.docx)'}</span>
                  </button>
                  <button
                    type="button"
                    className="btn-json-action"
                    onClick={handleCopyBulletinTableForWord}
                  >
                    {copiedTable ? <Check size={13} className="text-emerald" /> : <Copy size={13} />}
                    <span>{copiedTable ? 'Disalin untuk Word' : 'Salin Tabel (untuk Word)'}</span>
                  </button>
                </div>
                <button type="button" className="btn-secondary-compact" onClick={() => setTablePreviewOpen(false)}>
                  Tutup
                </button>
              </div>
            </div>
          </div>
        )}

        {/* Separate SIH3 v1.0.0 JSON Preview & Download Dialog */}
        {jsonPreviewOpen && (jsonResult?.sih3_json || jsonResult?.payload) && (
          <div className="json-preview-overlay" onClick={() => setJsonPreviewOpen(false)}>
            <div className="json-preview-modal" onClick={(e) => e.stopPropagation()}>
              <div className="json-preview-header">
                <div className="flex-align gap-2">
                  <FileCode size={18} className="text-forest" />
                  <div>
                    <h4 className="json-preview-title">
                      Output JSON Publikasi SIH3 v{jsonResult.schema_version || '1.0.0'} ({jsonResult.total_kecamatan || 80} Kecamatan, {jsonResult.total_regions || 7} Kab/Kota)
                    </h4>
                    <span className="json-preview-subtitle">
                      Periode: <strong>{jsonResult.period_label}</strong> ({jsonResult.period_id})
                      {jsonResult.file_size_bytes ? ` • Ukuran: ${(jsonResult.file_size_bytes / 1024).toFixed(1)} KB` : ''}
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
                  {JSON.stringify(jsonResult.sih3_json || jsonResult.payload, null, 2)}
                </pre>
              </div>
              <div className="json-preview-footer">
                <div className="flex-align gap-2 flex-wrap">
                  <button type="button" className="btn-json-action" onClick={handleCopyJson}>
                    {copiedJson ? <Check size={13} className="text-emerald" /> : <Copy size={13} />}
                    <span>{copiedJson ? 'Disalin' : 'Salin JSON'}</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => triggerJsonObjectDownload(jsonResult.sih3_json || jsonResult.payload, jsonResult.filename, { pretty: true })}
                    className="btn-json-action"
                  >
                    <Download size={13} />
                    <span>Unduh JSON SIH3 ({jsonResult.filename})</span>
                  </button>
                  <button
                    type="button"
                    onClick={handleDownloadGisGeojson}
                    className="btn-secondary-compact inline-flex items-center gap-1"
                    title="Unduh file GeoJSON poligon ringkas (< 1 MB) untuk keperluan QGIS/GIS"
                  >
                    <Download size={12} />
                    <span>Unduh GeoJSON (QGIS)</span>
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
