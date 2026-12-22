import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  Key,
  Plus,
  Trash2,
  Copy,
  Check,
  ExternalLink,
  RefreshCw,
  ShieldCheck,
  Link2,
  AlertCircle,
  BookOpen,
} from 'lucide-react';
import { API_BASE_URL, API_ENDPOINTS, authFetch } from '../config';

function formatLocalIsoDate(deltaDays = 0) {
  const dt = new Date();
  dt.setDate(dt.getDate() + deltaDays);
  const y = dt.getFullYear();
  const m = String(dt.getMonth() + 1).padStart(2, '0');
  const d = String(dt.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

export default function ExternalApiTab({ masterStations = [], onAlert }) {
  const [keys, setKeys] = useState([]);
  const [loadingKeys, setLoadingKeys] = useState(false);
  const [newKeyName, setNewKeyName] = useState('');
  const [creatingKey, setCreatingKey] = useState(false);
  const [revokingId, setRevokingId] = useState(null);
  const [newlyCreatedKey, setNewlyCreatedKey] = useState(null);
  const [copiedKey, setCopiedKey] = useState(false);
  const [copiedLink, setCopiedLink] = useState(false);
  const [localError, setLocalError] = useState('');

  // Quick API Link Builder State
  const [scope, setScope] = useState('station'); // 'station' | 'region' | 'all'
  const [selectedStationId, setSelectedStationId] = useState('');
  const [selectedRegion, setSelectedRegion] = useState('Bintan');
  const [timeMode, setTimeMode] = useState('range'); // 'range' | 'all'
  const [startDate, setStartDate] = useState(() => formatLocalIsoDate(-29));
  const [endDate, setEndDate] = useState(() => formatLocalIsoDate(0));
  const [aggMode, setAggMode] = useState('daily'); // 'daily' | 'dekadal' | 'monthly' | 'sum'
  const [outputFmt, setOutputFmt] = useState('csv'); // 'json' | 'csv'

  const fetchKeys = useCallback(async () => {
    setLoadingKeys(true);
    setLocalError('');
    try {
      const res = await authFetch(API_ENDPOINTS.SYSTEM_EXTERNAL_API_KEYS);
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || `HTTP ${res.status}`);
      }
      const data = await res.json();
      setKeys(data.keys || []);
    } catch (e) {
      setLocalError(e.message || 'Gagal memuat daftar kunci akses API.');
    } finally {
      setLoadingKeys(false);
    }
  }, []);

  useEffect(() => {
    fetchKeys();
  }, [fetchKeys]);

  // Extract sorted unique regions from masterStations
  const regionOptions = useMemo(() => {
    const s = new Set();
    (masterStations || []).forEach((st) => {
      const raw = (st.kabupaten || st.regency || '').trim();
      if (raw) s.add(raw);
    });
    if (s.size === 0) {
      return [
        'Kabupaten Bintan',
        'Kota Tanjungpinang',
        'Kota Batam',
        'Kabupaten Karimun',
        'Kabupaten Lingga',
        'Kabupaten Natuna',
        'Kabupaten Kepulauan Anambas',
      ];
    }
    return Array.from(s).sort();
  }, [masterStations]);

  useEffect(() => {
    if (!selectedStationId && masterStations && masterStations.length > 0) {
      setSelectedStationId(masterStations[0].station_id);
    }
  }, [masterStations, selectedStationId]);

  const handleCreateKey = async (e) => {
    e.preventDefault();
    const trimmed = newKeyName.trim();
    if (!trimmed) {
      setLocalError('Tuliskan nama penggunaan kunci akses terlebih dahulu.');
      return;
    }
    setCreatingKey(true);
    setLocalError('');
    try {
      const res = await authFetch(API_ENDPOINTS.SYSTEM_EXTERNAL_API_KEYS, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ key_name: trimmed }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `Gagal membuat kunci akses (HTTP ${res.status})`);
      }
      setNewlyCreatedKey(data.key || data);
      setNewKeyName('');
      if (onAlert) {
        onAlert({ type: 'success', message: 'Kunci akses API baru berhasil dibuat. Simpan sekarang karena hanya tampil sekali.' });
      }
      await fetchKeys();
    } catch (err) {
      setLocalError(err.message || 'Gagal membuat kunci akses API.');
    } finally {
      setCreatingKey(false);
    }
  };

  const handleRevokeKey = async (keyId, keyName) => {
    setRevokingId(keyId);
    setLocalError('');
    try {
      const res = await authFetch(API_ENDPOINTS.SYSTEM_EXTERNAL_API_KEY_REVOKE(keyId), {
        method: 'DELETE',
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `Gagal mencabut kunci akses (HTTP ${res.status})`);
      }
      if (newlyCreatedKey && newlyCreatedKey.id === keyId) {
        setNewlyCreatedKey(null);
      }
      if (onAlert) {
        onAlert({ type: 'success', message: `Kunci akses "${keyName}" telah dinonaktifkan.` });
      }
      await fetchKeys();
    } catch (err) {
      setLocalError(err.message || 'Gagal menonaktifkan kunci akses API.');
    } finally {
      setRevokingId(null);
    }
  };

  // Auto-upgrade aggregation to dekadal when user selects All 57 Stations + Full Series + Daily
  const isUnfilteredDailySeries = scope === 'all' && timeMode === 'all' && aggMode === 'daily';

  const builtApiUrl = useMemo(() => {
    const origin =
      API_BASE_URL || (typeof window !== 'undefined' && window.location ? window.location.origin : 'http://localhost:8000');
    const q = new URLSearchParams();
    if (scope === 'station' && selectedStationId) {
      q.set('station_id', selectedStationId);
    } else if (scope === 'region' && selectedRegion) {
      q.set('region', selectedRegion);
    }
    if (timeMode === 'all') {
      q.set('series', 'all');
    } else {
      if (startDate) q.set('start_date', startDate);
      if (endDate) q.set('end_date', endDate);
    }
    q.set('agg', isUnfilteredDailySeries ? 'dekadal' : aggMode);
    q.set('format', outputFmt);
    q.set('api_key', newlyCreatedKey?.api_key || 'MASUKKAN_KUNCI_API_ANDA');
    return `${origin}/api/external/v1/rainfall?${q.toString()}`;
  }, [
    scope,
    selectedStationId,
    selectedRegion,
    timeMode,
    startDate,
    endDate,
    aggMode,
    outputFmt,
    newlyCreatedKey,
    isUnfilteredDailySeries,
  ]);

  const copyText = async (text, setter) => {
    try {
      await navigator.clipboard.writeText(text);
      setter(true);
      window.setTimeout(() => setter(false), 2000);
    } catch {
      // Fallback for non-HTTPS LAN contexts
      const ta = document.createElement('textarea');
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      document.body.removeChild(ta);
      setter(true);
      window.setTimeout(() => setter(false), 2000);
    }
  };

  return (
    <div className="p-4 sm:p-5 space-y-5">
      {/* 1. API Keys Management Section */}
      <div className="bg-slate-50 border border-slate-200 rounded-xl p-4 space-y-4">
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
          <div className="flex items-start space-x-3">
            <div className="w-10 h-10 rounded-lg bg-sky-50 border border-sky-200 text-sky-800 flex items-center justify-center shrink-0">
              <Key size={20} />
            </div>
            <div>
              <div className="flex items-center flex-wrap gap-2">
                <h4 className="text-sm font-bold text-slate-800">Kelola Kunci Akses API (Baca-Saja)</h4>
                <span className="px-2 py-0.5 rounded-full text-[11px] font-bold bg-emerald-50 text-emerald-800 border border-emerald-200 inline-flex items-center gap-1">
                  <ShieldCheck size={12} />
                  <span>Hanya Baca Data Hujan &amp; Daftar Pos</span>
                </span>
              </div>
              <p className="text-xs text-slate-600 mt-0.5">
                Buat kunci akses khusus untuk penarikan data curah hujan otomatis dari Excel, Google Sheets, atau skrip analisis tanpa membuka akses ubah data.
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={fetchKeys}
            disabled={loadingKeys}
            className="inline-flex items-center space-x-1.5 px-3 py-1.5 bg-white hover:bg-slate-100 border border-slate-300 rounded-lg text-slate-700 text-xs font-semibold transition shrink-0"
          >
            <RefreshCw size={13} className={loadingKeys ? 'animate-spin' : ''} />
            <span>Segarkan</span>
          </button>
        </div>

        <form onSubmit={handleCreateKey} className="flex flex-col sm:flex-row gap-2">
          <input
            type="text"
            maxLength={100}
            className="flex-1 bg-white border border-slate-300 rounded-lg px-3 py-2 text-xs text-slate-800 focus:outline-none focus:border-sky-600"
            placeholder="Nama kunci akses (contoh: Rekap Excel Bulanan / Skrip Analisis Iklim)"
            value={newKeyName}
            onChange={(e) => setNewKeyName(e.target.value)}
          />
          <button
            type="submit"
            disabled={creatingKey}
            className="inline-flex items-center justify-center space-x-1.5 px-4 py-2 bg-[#1e3a5f] hover:bg-[#162d4a] text-white rounded-lg text-xs font-semibold transition disabled:opacity-60 shrink-0"
          >
            <Plus size={14} />
            <span>{creatingKey ? 'Membuat...' : 'Buat Kunci API'}</span>
          </button>
        </form>

        {localError && (
          <div className="p-2.5 bg-rose-50 border border-rose-200 rounded-lg text-rose-800 text-xs flex items-center space-x-2">
            <AlertCircle size={14} className="shrink-0" />
            <span>{localError}</span>
          </div>
        )}

        {newlyCreatedKey?.api_key && (
          <div className="p-3.5 bg-amber-50 border border-amber-300 rounded-lg space-y-2">
            <div className="text-xs font-bold text-amber-900">
              Kunci API Baru ({newlyCreatedKey.key_name}) — Salin sekarang! Kunci lengkap hanya ditampilkan satu kali.
            </div>
            <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2">
              <code className="flex-1 bg-white border border-amber-200 rounded px-2.5 py-1.5 font-mono text-xs text-slate-900 break-all">
                {newlyCreatedKey.api_key}
              </code>
              <button
                type="button"
                onClick={() => copyText(newlyCreatedKey.api_key, setCopiedKey)}
                className="inline-flex items-center justify-center space-x-1.5 px-3 py-1.5 bg-amber-700 hover:bg-amber-800 text-white rounded-md text-xs font-semibold transition shrink-0"
              >
                {copiedKey ? <Check size={13} /> : <Copy size={13} />}
                <span>{copiedKey ? 'Tersalin' : 'Salin Kunci API'}</span>
              </button>
            </div>
          </div>
        )}

        <div className="overflow-x-auto border border-slate-200 rounded-lg bg-white">
          <table className="w-full text-xs text-left">
            <thead className="bg-slate-100 text-slate-700 font-semibold border-b border-slate-200">
              <tr>
                <th className="py-2 px-3">Nama Kunci</th>
                <th className="py-2 px-3">Awalan Kunci</th>
                <th className="py-2 px-3 text-center">Status</th>
                <th className="py-2 px-3">Dibuat</th>
                <th className="py-2 px-3">Terakhir Digunakan</th>
                <th className="py-2 px-3 text-right">Aksi</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200">
              {loadingKeys ? (
                <tr>
                  <td colSpan={6} className="py-6 text-center text-slate-400">
                    Memuat daftar kunci akses API...
                  </td>
                </tr>
              ) : keys.length === 0 ? (
                <tr>
                  <td colSpan={6} className="py-6 text-center text-slate-500">
                    Belum ada kunci akses API terdaftar. Buat kunci pertama Anda di atas.
                  </td>
                </tr>
              ) : (
                keys.map((k) => (
                  <tr key={k.id} className="hover:bg-slate-50">
                    <td className="py-2 px-3 font-semibold text-slate-800">{k.key_name}</td>
                    <td className="py-2 px-3 font-mono text-slate-600">{k.key_prefix}••••••••</td>
                    <td className="py-2 px-3 text-center">
                      <span
                        className={`px-2 py-0.5 rounded-full text-[10px] font-bold border ${
                          k.is_active
                            ? 'bg-emerald-50 text-emerald-800 border-emerald-200'
                            : 'bg-slate-100 text-slate-500 border-slate-300'
                        }`}
                      >
                        {k.is_active ? 'Aktif' : 'Dicabut'}
                      </span>
                    </td>
                    <td className="py-2 px-3 font-mono text-[11px] text-slate-600">
                      {k.created_at ? k.created_at.replace('T', ' ').slice(0, 19) : '—'}
                    </td>
                    <td className="py-2 px-3 font-mono text-[11px] text-slate-600">
                      {k.last_used_at ? k.last_used_at.replace('T', ' ').slice(0, 19) : 'Belum pernah'}
                    </td>
                    <td className="py-2 px-3 text-right">
                      {k.is_active ? (
                        <button
                          type="button"
                          disabled={revokingId === k.id}
                          onClick={() => handleRevokeKey(k.id, k.key_name)}
                          className="inline-flex items-center space-x-1 px-2.5 py-1 bg-rose-50 hover:bg-rose-100 text-rose-700 border border-rose-200 rounded text-[11px] font-semibold transition disabled:opacity-50"
                        >
                          <Trash2 size={12} />
                          <span>{revokingId === k.id ? 'Mencabut...' : 'Cabut'}</span>
                        </button>
                      ) : (
                        <span className="text-[11px] text-slate-400">Nonaktif</span>
                      )}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* 2. Quick API Link Builder */}
      <div className="bg-white border border-slate-200 rounded-xl p-4 space-y-4">
        <div className="flex items-center space-x-2">
          <Link2 size={17} className="text-[#1e3a5f]" />
          <h4 className="text-sm font-bold text-slate-800">Pembuat Link API Cepat</h4>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-3">
          {/* Cakupan */}
          <div className="space-y-1">
            <label className="block text-[11px] font-bold text-slate-600 uppercase">Cakupan Pos</label>
            <select
              className="w-full bg-slate-50 border border-slate-300 rounded-lg px-2.5 py-2 text-xs font-medium text-slate-800"
              value={scope}
              onChange={(e) => setScope(e.target.value)}
            >
              <option value="station">Per Pos</option>
              <option value="region">Per Wilayah</option>
              <option value="all">Semua 57 Pos</option>
            </select>
          </div>

          {/* Pilihan Pos / Wilayah */}
          {scope === 'station' && (
            <div className="space-y-1">
              <label className="block text-[11px] font-bold text-slate-600 uppercase">Pilih Pos Hujan</label>
              <select
                className="w-full bg-slate-50 border border-slate-300 rounded-lg px-2.5 py-2 text-xs font-medium text-slate-800"
                value={selectedStationId}
                onChange={(e) => setSelectedStationId(e.target.value)}
              >
                {(masterStations || []).map((st) => (
                  <option key={st.station_id} value={st.station_id}>
                    {st.station_name} ({st.station_id})
                  </option>
                ))}
              </select>
            </div>
          )}

          {scope === 'region' && (
            <div className="space-y-1">
              <label className="block text-[11px] font-bold text-slate-600 uppercase">Pilih Wilayah</label>
              <select
                className="w-full bg-slate-50 border border-slate-300 rounded-lg px-2.5 py-2 text-xs font-medium text-slate-800"
                value={selectedRegion}
                onChange={(e) => setSelectedRegion(e.target.value)}
              >
                {regionOptions.map((reg) => (
                  <option key={reg} value={reg}>
                    {reg}
                  </option>
                ))}
              </select>
            </div>
          )}

          {/* Periode vs Seluruh Series */}
          <div className="space-y-1">
            <label className="block text-[11px] font-bold text-slate-600 uppercase">Rentang Waktu</label>
            <select
              className="w-full bg-slate-50 border border-slate-300 rounded-lg px-2.5 py-2 text-xs font-medium text-slate-800"
              value={timeMode}
              onChange={(e) => setTimeMode(e.target.value)}
            >
              <option value="range">Periode Tertentu</option>
              <option value="all">Seluruh Series</option>
            </select>
          </div>

          {/* Agregasi */}
          <div className="space-y-1">
            <label className="block text-[11px] font-bold text-slate-600 uppercase">Agregasi</label>
            <select
              className="w-full bg-slate-50 border border-slate-300 rounded-lg px-2.5 py-2 text-xs font-medium text-slate-800"
              value={isUnfilteredDailySeries ? 'dekadal' : aggMode}
              onChange={(e) => setAggMode(e.target.value)}
            >
              <option value="daily" disabled={scope === 'all' && timeMode === 'all'}>
                Harian {scope === 'all' && timeMode === 'all' ? '(Pilih pos/wilayah/periode)' : ''}
              </option>
              <option value="dekadal">Dasarian</option>
              <option value="monthly">Bulanan</option>
              <option value="sum">Total Periode</option>
            </select>
          </div>

          {timeMode === 'range' && (
            <>
              <div className="space-y-1">
                <label className="block text-[11px] font-bold text-slate-600 uppercase">Tanggal Mulai</label>
                <input
                  type="date"
                  className="w-full bg-slate-50 border border-slate-300 rounded-lg px-2.5 py-2 text-xs font-mono text-slate-800"
                  value={startDate}
                  onChange={(e) => setStartDate(e.target.value)}
                />
              </div>
              <div className="space-y-1">
                <label className="block text-[11px] font-bold text-slate-600 uppercase">Tanggal Selesai</label>
                <input
                  type="date"
                  className="w-full bg-slate-50 border border-slate-300 rounded-lg px-2.5 py-2 text-xs font-mono text-slate-800"
                  value={endDate}
                  onChange={(e) => setEndDate(e.target.value)}
                />
              </div>
            </>
          )}

          {/* Format Output */}
          <div className="space-y-1">
            <label className="block text-[11px] font-bold text-slate-600 uppercase">Format Data</label>
            <select
              className="w-full bg-slate-50 border border-slate-300 rounded-lg px-2.5 py-2 text-xs font-medium text-slate-800"
              value={outputFmt}
              onChange={(e) => setOutputFmt(e.target.value)}
            >
              <option value="csv">CSV (Excel / Sheets)</option>
              <option value="json">JSON (Aplikasi / Skrip)</option>
            </select>
          </div>
        </div>

        {/* Generated URL Box */}
        <div className="bg-slate-50 border border-slate-200 rounded-lg p-3 space-y-2.5">
          <div className="font-mono text-[11px] text-slate-800 break-all bg-white border border-slate-200 rounded px-3 py-2">
            {builtApiUrl}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => copyText(builtApiUrl, setCopiedLink)}
              className="inline-flex items-center space-x-1.5 px-3 py-1.5 bg-[#1e3a5f] hover:bg-[#162d4a] text-white rounded-md text-xs font-semibold transition"
            >
              {copiedLink ? <Check size={13} /> : <Copy size={13} />}
              <span>{copiedLink ? 'Link Tersalin' : 'Salin Link API'}</span>
            </button>
            <a
              href={builtApiUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center space-x-1.5 px-3 py-1.5 bg-white hover:bg-slate-100 border border-slate-300 text-slate-800 rounded-md text-xs font-semibold transition"
            >
              <ExternalLink size={13} />
              <span>Uji Link (Tab Baru)</span>
            </a>
          </div>
        </div>

        {/* Compact 3-line Usage Hints */}
        <div className="bg-sky-50/70 border border-sky-200 rounded-lg p-3 space-y-1.5 text-xs text-slate-700">
          <div className="font-bold text-sky-900 flex items-center gap-1.5">
            <BookOpen size={14} />
            <span>Contoh Penggunaan Cepat</span>
          </div>
          <div>
            <strong>Excel:</strong> Buka tab <code>Data → From Web</code>, tempel link format <code>CSV</code> di atas lalu klik Muat.
          </div>
          <div>
            <strong>Google Sheets:</strong> Ketik rumus <code>=IMPORTDATA(&quot;{builtApiUrl}&quot;)</code> pada sel A1.
          </div>
          <div>
            <strong>Python:</strong> <code>pd.read_csv(&quot;...&quot;)</code> untuk CSV atau <code>requests.get(url, headers=&#123;&quot;X-API-Key&quot;: key&#125;)</code> untuk JSON.
          </div>
        </div>
      </div>
    </div>
  );
}
