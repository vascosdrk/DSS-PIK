import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  Plus,
  Check,
  X,
  Edit3,
  Trash2,
  ShieldCheck,
  MapPin,
  BookOpen,
  RefreshCw,
  AlertTriangle,
  CheckCircle2,
  Clock,
  FileCheck2,
  Send,
} from 'lucide-react';
import { API_ENDPOINTS, authFetch } from '../../config';

const PHK_BINTAN_17_STATIONS = [
  'Bintan Utara',
  'Ekang Anculai',
  'Poyotomo',
  'Bintan Buyu',
  'Batu 18 Kijang',
  'Sungai Enam',
  'Toapaya',
  'Kawal',
  'Malang Rapat',
  'Berakit',
  'Teluk Sasa',
  'Sebung Pereh',
  'Senggarang',
  'Tanjungpinang Kota',
  'Galang Batang',
  'Dompak',
  'Lagoi',
];

const PPAC_2027_ROSTER = [
  'Robbi Akbar Anugrah',
  'Arifah Dwi Yuliani',
  'Miranda Putri Permatasari',
  'M. Fadris Dwiandoko',
  'Rizqi Nur Fitriani',
  'Aurelia Ira Stevi Manabung',
];

const SUB_SECTIONS = [
  { id: 'PELAYANAN_DATA', label: 'Pelayanan Data' },
  { id: 'KOORDINASI', label: 'Koordinasi' },
  { id: 'NARASUMBER', label: 'Narasumber' },
  { id: 'INSPEKSI_PHK', label: 'Inspeksi PHK 2027' },
  { id: 'PIC_BULETIN', label: 'PIC Buletin 2027' },
  { id: 'KOMPETENSI', label: 'Kompetensi' },
];

const CHECKLIST_LABELS = {
  KOORDINASI: [
    { key: 'surat_masuk', label: 'Surat Masuk' },
    { key: 'surat_tugas', label: 'Surat Tugas' },
    { key: 'laporan', label: 'Laporan' },
  ],
  NARASUMBER: [
    { key: 'surat_masuk', label: 'Surat Masuk' },
    { key: 'surat_tugas', label: 'Surat Tugas' },
    { key: 'identitas_pemohon', label: 'Identitas Pemohon' },
  ],
  KOMPETENSI: [
    { key: 'arsip_registrasi', label: 'Arsip Registrasi' },
    { key: 'materi', label: 'Materi' },
    { key: 'laporan', label: 'Laporan' },
  ],
};

function computePreviewSla(tpStr, ttStr) {
  if (!tpStr || !ttStr) return { duration: null, score: null, label: 'Belum selesai' };
  const a = new Date(`${tpStr}T00:00:00Z`);
  const b = new Date(`${ttStr}T00:00:00Z`);
  const duration = Math.round((b.getTime() - a.getTime()) / 86400000);
  const delta = Math.max(0, duration);
  const score = delta <= 3 ? 100 : Math.round((3 / delta) * 10000) / 100;
  return { duration, score, label: `${score.toFixed(score % 1 === 0 ? 0 : 2)}% (${duration} hr)` };
}

export default function AdditionalActivitiesTab({
  year,
  monthNames,
  personnel = [],
  onAnyChanged,
}) {
  const [section, setSection] = useState('PELAYANAN_DATA');
  const [loading, setLoading] = useState(false);
  const [toastMsg, setToastMsg] = useState(null);
  const [errorMsg, setErrorMsg] = useState(null);

  // Loaded datasets
  const [dsData, setDsData] = useState({ items: [], summary: {} });
  const [extData, setExtData] = useState({ items: [] });
  const [inspData, setInspData] = useState({ items: [], summary: {} });
  const [bulData, setBulData] = useState({ items: [], summary: {} });

  // Active modals
  const [dsModal, setDsModal] = useState(null); // null | { mode: 'create'|'edit', item }
  const [extModal, setExtModal] = useState(null); // null | { mode, type, item }
  const [inspModal, setInspModal] = useState(null); // null | { mode: 'create'|'edit', item }
  const [bulModal, setBulModal] = useState(null); // null | bulletin item
  const [busyId, setBusyId] = useState(null);

  const defaultKetuaId = useMemo(() => {
    const k = personnel.find((p) => p.role === 'ketua_tim');
    return k ? k.id : personnel[0]?.id || null;
  }, [personnel]);

  const showToast = (msg) => {
    setToastMsg(msg);
    setTimeout(() => setToastMsg(null), 3200);
  };

  const loadSectionData = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      if (section === 'PELAYANAN_DATA') {
        const res = await authFetch(API_ENDPOINTS.LOGBOOK_DATA_SERVICES({ year }));
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        setDsData(await res.json());
      } else if (['KOORDINASI', 'NARASUMBER', 'KOMPETENSI'].includes(section)) {
        const res = await authFetch(
          API_ENDPOINTS.LOGBOOK_EXTERNAL_ACTIVITIES({ activity_type: section, year })
        );
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        setExtData(await res.json());
      } else if (section === 'INSPEKSI_PHK') {
        const res = await authFetch(API_ENDPOINTS.LOGBOOK_INSPECTIONS({ year }));
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        setInspData(await res.json());
      } else if (section === 'PIC_BULETIN') {
        const res = await authFetch(API_ENDPOINTS.LOGBOOK_BULLETINS({ year }));
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        setBulData(await res.json());
      }
    } catch (err) {
      setErrorMsg(`Gagal memuat data: ${err.message}`);
    } finally {
      setLoading(false);
    }
  }, [section, year]);

  useEffect(() => {
    loadSectionData();
  }, [loadSectionData]);

  const notifyRefresh = (msg) => {
    if (msg) showToast(msg);
    loadSectionData();
    if (onAnyChanged) onAnyChanged();
  };

  // --- Quick Paraf helpers ---
  const handleToggleParaf = async (url, currentStatus) => {
    const nextStatus = currentStatus === 'APPROVED' ? 'PENDING' : 'APPROVED';
    try {
      const res = await authFetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          paraf_status: nextStatus,
          paraf_by_id: nextStatus === 'APPROVED' ? defaultKetuaId : null,
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      notifyRefresh(nextStatus === 'APPROVED' ? 'Paraf disetujui.' : 'Paraf dikembalikan ke Menunggu.');
    } catch (err) {
      setErrorMsg(err.message);
    }
  };

  const handleDeleteItem = async (url, label) => {
    try {
      const res = await authFetch(url, { method: 'DELETE' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      notifyRefresh(`${label} dihapus.`);
    } catch (err) {
      setErrorMsg(err.message);
    }
  };

  // --- Bulletin inline toggle & sync ---
  const handleBulletinUpdate = async (bul, patch) => {
    setBusyId(`bul-${bul.id}`);
    try {
      const res = await authFetch(API_ENDPOINTS.LOGBOOK_BULLETIN_ITEM(bul.id), {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch),
      });
      if (!res.ok) {
        const b = await res.json().catch(() => ({}));
        throw new Error(b.detail || `HTTP ${res.status}`);
      }
      notifyRefresh();
    } catch (err) {
      setErrorMsg(err.message);
    } finally {
      setBusyId(null);
    }
  };

  const handleSyncBulletin = async (bul) => {
    setBusyId(`sync-${bul.id}`);
    try {
      const res = await authFetch(API_ENDPOINTS.LOGBOOK_BULLETIN_SYNC(bul.id), {
        method: 'POST',
      });
      if (!res.ok) {
        const b = await res.json().catch(() => ({}));
        throw new Error(b.detail || `HTTP ${res.status}`);
      }
      notifyRefresh(`Buletin ${bul.month_label} ${bul.year} berhasil dicatat ke Matriks Logbook (BUL_10).`);
    } catch (err) {
      setErrorMsg(err.message);
    } finally {
      setBusyId(null);
    }
  };

  const todayIso = new Date().toISOString().slice(0, 10);

  return (
    <div className="logbook-additional-section">
      {/* Inner Pill Selector + Single Action Bar */}
      <section className="ds-card logbook-toolbar-card">
        <div className="logbook-toolbar-row">
          <div className="ds-segmented logbook-wrap-segmented" role="tablist" aria-label="Kategori Kegiatan Tambahan">
            {SUB_SECTIONS.map((s) => (
              <button
                key={s.id}
                type="button"
                role="tab"
                aria-selected={section === s.id}
                className={`ds-segmented-btn ${section === s.id ? 'active' : ''}`}
                onClick={() => setSection(s.id)}
              >
                {s.label}
              </button>
            ))}
          </div>

          <div className="logbook-toolbar-actions">
            {section === 'PELAYANAN_DATA' && (
              <button
                type="button"
                className="ds-btn-primary"
                onClick={() =>
                  setDsModal({
                    mode: 'create',
                    item: {
                      agency_name: '',
                      request_date: todayIso,
                      data_description: '',
                      completed_date: '',
                      chk_surat_balasan: false,
                      chk_identitas_pemohon: false,
                      chk_skm: false,
                      chk_logbook_ptsp: false,
                      personnel_ids: [],
                      notes: '',
                    },
                  })
                }
              >
                <Plus size={14} />
                <span>Tambah Pelayanan Data</span>
              </button>
            )}
            {['KOORDINASI', 'NARASUMBER', 'KOMPETENSI'].includes(section) && (
              <button
                type="button"
                className="ds-btn-primary"
                onClick={() =>
                  setExtModal({
                    mode: 'create',
                    type: section,
                    item: {
                      activity_type: section,
                      activity_date: todayIso,
                      end_date: '',
                      title: '',
                      topic: '',
                      organizer: '',
                      checklist: Object.fromEntries(
                        (CHECKLIST_LABELS[section] || []).map((c) => [c.key, false])
                      ),
                      personnel_ids: [],
                      evidence_note: '',
                    },
                  })
                }
              >
                <Plus size={14} />
                <span>
                  Tambah {section === 'KOORDINASI' ? 'Koordinasi' : section === 'NARASUMBER' ? 'Narasumber' : 'Kompetensi'}
                </span>
              </button>
            )}
            {section === 'INSPEKSI_PHK' && (
              <button
                type="button"
                className="ds-btn-primary"
                onClick={() =>
                  setInspModal({
                    mode: 'create',
                    item: {
                      year,
                      month: new Date().getMonth() + 1,
                      inspection_type: 'ADHOC',
                      title: '',
                      scheduled_date: todayIso,
                      completed_date: '',
                      locations: [],
                      work_items: [],
                      assigned_team_text: '',
                      tim_api_personnel_ids: [],
                      chk_surat_tugas: false,
                      chk_laporan_inspeksi: false,
                      status: 'TERJADWAL',
                      notes: '',
                    },
                  })
                }
              >
                <Plus size={14} />
                <span>Tambah Inspeksi Ad-Hoc</span>
              </button>
            )}
          </div>
        </div>
      </section>

      {errorMsg && (
        <div className="logbook-error-banner" role="alert">
          <AlertTriangle size={15} />
          <span>{errorMsg}</span>
        </div>
      )}
      {toastMsg && (
        <div className="logbook-toast" role="status">
          <Check size={15} />
          <span>{toastMsg}</span>
        </div>
      )}

      {/* ================================================================
          1. PELAYANAN DATA (KPI UTAMA #11)
         ================================================================ */}
      {section === 'PELAYANAN_DATA' && (
        <>
          <div className="logbook-mini-kpi-strip">
            <div className="ds-card logbook-mini-kpi">
              <span>Total Layanan ({year})</span>
              <strong className="tabular-nums">{dsData.summary?.total || 0}</strong>
            </div>
            <div className="ds-card logbook-mini-kpi">
              <span>Rata-rata Skor SLA (≤3 Hari = 100%)</span>
              <strong className="tabular-nums">
                {dsData.summary?.avg_sla_score_pct != null
                  ? `${Number(dsData.summary.avg_sla_score_pct).toFixed(1)}%`
                  : '—'}
              </strong>
            </div>
            <div className="ds-card logbook-mini-kpi">
              <span>Kelengkapan 4 Berkas</span>
              <strong className="tabular-nums">
                {dsData.summary?.complete_docs_count || 0}/{dsData.summary?.total || 0} (
                {dsData.summary?.complete_docs_pct || 0}%)
              </strong>
            </div>
          </div>

          <section className="ds-card logbook-table-card">
            <div className="logbook-table-scroll">
              <table className="logbook-data-table">
                <thead>
                  <tr>
                    <th>No</th>
                    <th className="col-align-left">Asal Instansi &amp; Deskripsi Data</th>
                    <th>TP</th>
                    <th>TT</th>
                    <th>Durasi</th>
                    <th>Skor SLA</th>
                    <th title="Surat Balasan">SB</th>
                    <th title="Identitas Pemohon">ID</th>
                    <th title="Survei Kepuasan Masyarakat">SKM</th>
                    <th title="Logbook PTSP">PTSP</th>
                    <th>Pelaksana</th>
                    <th>Paraf</th>
                    <th>Aksi</th>
                  </tr>
                </thead>
                <tbody>
                  {loading && dsData.items.length === 0 ? (
                    <tr>
                      <td colSpan={13} className="logbook-empty-state">Memuat pelayanan data...</td>
                    </tr>
                  ) : dsData.items.length === 0 ? (
                    <tr>
                      <td colSpan={13} className="logbook-empty-state">
                        Belum ada permohonan pelayanan data tercatat untuk {year}.
                      </td>
                    </tr>
                  ) : (
                    dsData.items.map((it, idx) => (
                      <tr key={it.id}>
                        <td className="tabular-nums">{idx + 1}</td>
                        <td className="col-align-left">
                          <strong>{it.agency_name}</strong>
                          <div className="logbook-sub-desc">{it.data_description}</div>
                        </td>
                        <td className="tabular-nums">{it.request_date}</td>
                        <td className="tabular-nums">{it.completed_date || '—'}</td>
                        <td className="tabular-nums">
                          {it.duration_days !== null ? `${it.duration_days} hr` : '—'}
                        </td>
                        <td>
                          {it.sla_score_pct !== null ? (
                            <span
                              className={`logbook-cell-pill ${
                                it.sla_score_pct >= 100
                                  ? 'cell-score-full'
                                  : it.sla_score_pct >= 50
                                  ? 'cell-score-partial'
                                  : 'cell-score-zero'
                              } tabular-nums`}
                            >
                              {it.sla_score_pct.toFixed(it.sla_score_pct % 1 === 0 ? 0 : 1)}%
                            </span>
                          ) : (
                            <span className="logbook-kpi-muted">Proses</span>
                          )}
                        </td>
                        <td>{it.chk_surat_balasan ? <Check size={14} className="logbook-paraf-check" /> : '—'}</td>
                        <td>{it.chk_identitas_pemohon ? <Check size={14} className="logbook-paraf-check" /> : '—'}</td>
                        <td>{it.chk_skm ? <Check size={14} className="logbook-paraf-check" /> : '—'}</td>
                        <td>{it.chk_logbook_ptsp ? <Check size={14} className="logbook-paraf-check" /> : '—'}</td>
                        <td>{it.personnel_names || '—'}</td>
                        <td>
                          <button
                            type="button"
                            className={`logbook-paraf-pill ${
                              it.paraf_status === 'APPROVED' ? 'approved' : 'pending'
                            }`}
                            onClick={() =>
                              handleToggleParaf(API_ENDPOINTS.LOGBOOK_DATA_SERVICE_PARAF(it.id), it.paraf_status)
                            }
                            title="Klik untuk ubah status paraf"
                          >
                            {it.paraf_status === 'APPROVED' ? 'Disetujui' : 'Pending'}
                          </button>
                        </td>
                        <td>
                          <div className="logbook-row-actions">
                            <button
                              type="button"
                              className="logbook-action-btn"
                              onClick={() => setDsModal({ mode: 'edit', item: { ...it } })}
                              title="Edit"
                            >
                              <Edit3 size={14} />
                            </button>
                            <button
                              type="button"
                              className="logbook-action-btn danger"
                              onClick={() =>
                                handleDeleteItem(API_ENDPOINTS.LOGBOOK_DATA_SERVICE_ITEM(it.id), 'Pelayanan data')
                              }
                              title="Hapus"
                            >
                              <Trash2 size={14} />
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}

      {/* ================================================================
          2. KOORDINASI / NARASUMBER / KOMPETENSI
         ================================================================ */}
      {['KOORDINASI', 'NARASUMBER', 'KOMPETENSI'].includes(section) && (
        <section className="ds-card logbook-table-card">
          <div className="logbook-table-scroll">
            <table className="logbook-data-table">
              <thead>
                <tr>
                  <th>No</th>
                  <th>Tanggal</th>
                  <th className="col-align-left">Nama Kegiatan &amp; Topik</th>
                  <th className="col-align-left">Penyelenggara</th>
                  <th>Berkas</th>
                  <th>Pelaksana</th>
                  <th>Paraf</th>
                  <th>Aksi</th>
                </tr>
              </thead>
              <tbody>
                {loading && extData.items.length === 0 ? (
                  <tr>
                    <td colSpan={8} className="logbook-empty-state">Memuat daftar kegiatan...</td>
                  </tr>
                ) : extData.items.length === 0 ? (
                  <tr>
                    <td colSpan={8} className="logbook-empty-state">
                      Belum ada kegiatan {section.toLowerCase()} tercatat untuk {year}.
                    </td>
                  </tr>
                ) : (
                  extData.items.map((it, idx) => (
                    <tr key={it.id}>
                      <td className="tabular-nums">{idx + 1}</td>
                      <td className="tabular-nums">
                        {it.activity_date}
                        {it.end_date && it.end_date !== it.activity_date ? ` s.d. ${it.end_date}` : ''}
                      </td>
                      <td className="col-align-left">
                        <strong>{it.title}</strong>
                        {it.topic && <div className="logbook-sub-desc">{it.topic}</div>}
                      </td>
                      <td className="col-align-left">{it.organizer || '—'}</td>
                      <td className="tabular-nums">
                        <span
                          className={`logbook-cell-pill ${
                            it.completeness_done === it.completeness_total
                              ? 'cell-score-full'
                              : 'cell-score-partial'
                          }`}
                        >
                          {it.completeness_done}/{it.completeness_total}
                        </span>
                      </td>
                      <td>{it.personnel_names || '—'}</td>
                      <td>
                        <button
                          type="button"
                          className={`logbook-paraf-pill ${
                            it.paraf_status === 'APPROVED' ? 'approved' : 'pending'
                          }`}
                          onClick={() =>
                            handleToggleParaf(API_ENDPOINTS.LOGBOOK_EXTERNAL_ACTIVITY_PARAF(it.id), it.paraf_status)
                          }
                        >
                          {it.paraf_status === 'APPROVED' ? 'Disetujui' : 'Pending'}
                        </button>
                      </td>
                      <td>
                        <div className="logbook-row-actions">
                          <button
                            type="button"
                            className="logbook-action-btn"
                            onClick={() => setExtModal({ mode: 'edit', type: section, item: { ...it } })}
                            title="Edit"
                          >
                            <Edit3 size={14} />
                          </button>
                          <button
                            type="button"
                            className="logbook-action-btn danger"
                            onClick={() =>
                              handleDeleteItem(API_ENDPOINTS.LOGBOOK_EXTERNAL_ACTIVITY_ITEM(it.id), 'Kegiatan')
                            }
                            title="Hapus"
                          >
                            <Trash2 size={14} />
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* ================================================================
          3. INSPEKSI PHK 2027 TRACKER
         ================================================================ */}
      {section === 'INSPEKSI_PHK' && (
        <div className="logbook-insp-grid">
          {inspData.items.map((insp) => {
            const pct =
              insp.work_total_count > 0
                ? Math.round((insp.work_done_count / insp.work_total_count) * 100)
                : 0;
            const isKhusus = insp.inspection_type === 'KHUSUS';
            return (
              <div
                key={insp.id}
                className={`ds-card logbook-insp-card ${isKhusus ? 'is-khusus' : ''}`}
                onClick={() => setInspModal({ mode: 'edit', item: JSON.parse(JSON.stringify(insp)) })}
                role="button"
                tabIndex={0}
              >
                <div className="logbook-insp-head">
                  <div className="logbook-modal-badges">
                    <span className={`logbook-cat-pill ${isKhusus ? 'tone-khusus' : ''}`}>
                      {insp.inspection_type === 'KHUSUS'
                        ? 'Kegiatan Khusus'
                        : insp.inspection_type === 'RUTIN'
                        ? 'Inspeksi Rutin'
                        : 'Ad-Hoc'}
                    </span>
                    <span className="logbook-date-pill">
                      {monthNames[insp.month - 1]} {insp.year}
                    </span>
                  </div>
                  <span
                    className={`logbook-paraf-pill ${
                      insp.status === 'SELESAI'
                        ? 'approved'
                        : insp.status === 'PROSES'
                        ? 'pending'
                        : 'neutral'
                    }`}
                  >
                    {insp.status}
                  </span>
                </div>

                <h4 className="logbook-insp-title">{insp.title}</h4>
                <p className="logbook-insp-team">
                  <strong>Tim:</strong> {insp.assigned_team_text || '—'}
                </p>

                <div className="logbook-insp-locs">
                  <MapPin size={13} />
                  <span>
                    {insp.locations.slice(0, 5).join(', ')}
                    {insp.locations.length > 5 ? ` +${insp.locations.length - 5} pos lainnya` : ''}
                  </span>
                </div>

                <div className="logbook-progress-row">
                  <div className="logbook-progress-meta">
                    <span className="logbook-kpi-muted">Progres Item Pos</span>
                    <span className="tabular-nums">
                      <strong>
                        {insp.work_done_count}/{insp.work_total_count}
                      </strong>{' '}
                      ({pct}%)
                    </span>
                  </div>
                  <div className="logbook-progress-track">
                    <div
                      className={`logbook-progress-fill ${pct === 100 ? 'tone-emerald' : 'tone-tint'}`}
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                </div>

                <div className="logbook-insp-footer">
                  <span className={insp.chk_surat_tugas ? 'doc-ok' : 'doc-miss'}>
                    <FileCheck2 size={12} /> Surat Tugas
                  </span>
                  <span className={insp.chk_laporan_inspeksi ? 'doc-ok' : 'doc-miss'}>
                    <FileCheck2 size={12} /> Laporan
                  </span>
                  <span className="logbook-kpi-muted">
                    Paraf: {insp.paraf_status === 'APPROVED' ? 'Disetujui' : 'Pending'}
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* ================================================================
          4. PIC BULETIN CUACA & IKLIM 2027 TRACKER
         ================================================================ */}
      {section === 'PIC_BULETIN' && (
        <>
          <div className="ds-card logbook-redaktur-banner">
            <div className="logbook-redaktur-left">
              <BookOpen size={18} className="logbook-title-icon" />
              <div>
                <strong>Redaktur Buletin Cuaca &amp; Iklim {year}:</strong>{' '}
                <span>
                  {bulData.redaktur_1 || 'Atikah Rozanah Niri'} &amp; {bulData.redaktur_2 || 'Hayu Nur Mahron'}
                </span>
              </div>
            </div>
            <div className="logbook-redaktur-stats tabular-nums">
              Selesai Diseminasi: <strong>{bulData.summary?.dissem_done_count || 0}/{bulData.summary?.total || 12}</strong> (
              {bulData.summary?.completion_pct || 0}%)
            </div>
          </div>

          <section className="ds-card logbook-table-card">
            <div className="logbook-table-scroll">
              <table className="logbook-data-table">
                <thead>
                  <tr>
                    <th>Bulan</th>
                    <th className="col-align-left">PIC Tim API</th>
                    <th className="col-align-left">PIC Tim PPAC</th>
                    <th>Penyusunan (≤ Tgl 15)</th>
                    <th>QC Redaktur (≤ Tgl 18)</th>
                    <th>Diseminasi (≤ Tgl 20)</th>
                    <th>Kanal Diseminasi</th>
                    <th>Logbook (BUL_10)</th>
                    <th>Ubah PIC</th>
                  </tr>
                </thead>
                <tbody>
                  {bulData.items.map((bul) => {
                    const ch = bul.dissem_channels || {};
                    const isBusy = busyId === `bul-${bul.id}` || busyId === `sync-${bul.id}`;
                    return (
                      <tr key={bul.id}>
                        <td>
                          <strong>{bul.month_label}</strong>
                        </td>
                        <td className="col-align-left">
                          <span>{bul.pic_api_name}</span>
                          {bul.is_customized && (
                            <span className="logbook-custom-badge" title="Penugasan PIC / Redaktur telah disesuaikan dari jadwal awal">
                              Disesuaikan
                            </span>
                          )}
                        </td>
                        <td className="col-align-left">{bul.pic_ppac_name}</td>
                        <td>
                          <button
                            type="button"
                            disabled={isBusy}
                            className={`logbook-stage-pill ${
                              bul.stage_draft_done
                                ? 'done'
                                : bul.stage_draft_overdue
                                ? 'overdue'
                                : 'idle'
                            }`}
                            onClick={() =>
                              handleBulletinUpdate(bul, { stage_draft_done: !bul.stage_draft_done })
                            }
                          >
                            {bul.stage_draft_done ? <Check size={12} /> : <Clock size={12} />}
                            <span className="tabular-nums">
                              {bul.stage_draft_done
                                ? bul.stage_draft_date || 'Selesai'
                                : bul.stage_draft_overdue
                                ? 'Terlambat'
                                : 'Belum'}
                            </span>
                          </button>
                        </td>
                        <td>
                          <button
                            type="button"
                            disabled={isBusy}
                            className={`logbook-stage-pill ${
                              bul.stage_qc_done ? 'done' : bul.stage_qc_overdue ? 'overdue' : 'idle'
                            }`}
                            onClick={() =>
                              handleBulletinUpdate(bul, { stage_qc_done: !bul.stage_qc_done })
                            }
                          >
                            {bul.stage_qc_done ? <Check size={12} /> : <Clock size={12} />}
                            <span className="tabular-nums">
                              {bul.stage_qc_done
                                ? bul.stage_qc_date || 'Selesai'
                                : bul.stage_qc_overdue
                                ? 'Terlambat'
                                : 'Belum'}
                            </span>
                          </button>
                        </td>
                        <td>
                          <button
                            type="button"
                            disabled={isBusy}
                            className={`logbook-stage-pill ${
                              bul.stage_dissem_done
                                ? 'done'
                                : bul.stage_dissem_overdue
                                ? 'overdue'
                                : 'idle'
                            }`}
                            onClick={() =>
                              handleBulletinUpdate(bul, { stage_dissem_done: !bul.stage_dissem_done })
                            }
                          >
                            {bul.stage_dissem_done ? <Check size={12} /> : <Clock size={12} />}
                            <span className="tabular-nums">
                              {bul.stage_dissem_done
                                ? bul.stage_dissem_date || 'Selesai'
                                : bul.stage_dissem_overdue
                                ? 'Terlambat'
                                : 'Belum'}
                            </span>
                          </button>
                        </td>
                        <td>
                          <div className="logbook-channel-checks">
                            {[
                              { key: 'wa', label: 'WA' },
                              { key: 'email_40', label: 'Email' },
                              { key: 'sih3_kepri', label: 'SIH3' },
                              { key: 'web_stamet', label: 'Web' },
                            ].map((c) => (
                              <button
                                key={c.key}
                                type="button"
                                disabled={isBusy}
                                className={`logbook-ch-chip ${ch[c.key] ? 'active' : ''}`}
                                onClick={() =>
                                  handleBulletinUpdate(bul, {
                                    dissem_channels: { ...ch, [c.key]: !ch[c.key] },
                                  })
                                }
                              >
                                {c.label}
                              </button>
                            ))}
                          </div>
                        </td>
                        <td>
                          {bul.synced_entry_id ? (
                            <span className="logbook-paraf-pill approved">
                              <CheckCircle2 size={12} /> Tercatat
                            </span>
                          ) : (
                            <button
                              type="button"
                              className="ds-btn-secondary logbook-sync-btn"
                              disabled={!bul.stage_dissem_done || isBusy}
                              onClick={() => handleSyncBulletin(bul)}
                              title={
                                bul.stage_dissem_done
                                  ? 'Catat otomatis ke Matriks Logbook (BUL_10) untuk semua personel Tim API'
                                  : 'Selesaikan tahap Diseminasi terlebih dahulu'
                              }
                            >
                              <Send size={12} />
                              <span>Catat BUL_10</span>
                            </button>
                          )}
                        </td>
                        <td>
                          <button
                            type="button"
                            className="ds-btn-secondary logbook-sync-btn"
                            disabled={isBusy}
                            onClick={() => setBulModal({ ...bul })}
                            title="Ubah PIC Tim API, PIC Tim PPAC, Redaktur, atau catatan"
                          >
                            <Edit3 size={12} />
                            <span>Ubah PIC / Detail</span>
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}

      {/* ================================================================
          MODAL: PELAYANAN DATA ADD/EDIT
         ================================================================ */}
      {dsModal && (
        <DataServiceModal
          modalState={dsModal}
          personnel={personnel}
          onClose={() => setDsModal(null)}
          onSaved={(msg) => {
            setDsModal(null);
            notifyRefresh(msg);
          }}
        />
      )}

      {/* ================================================================
          MODAL: EXTERNAL ACTIVITY ADD/EDIT
         ================================================================ */}
      {extModal && (
        <ExternalActivityModal
          modalState={extModal}
          personnel={personnel}
          onClose={() => setExtModal(null)}
          onSaved={(msg) => {
            setExtModal(null);
            notifyRefresh(msg);
          }}
        />
      )}

      {/* ================================================================
          MODAL: INSPEKSI PHK DETAIL/EDIT/CREATE
         ================================================================ */}
      {inspModal && (
        <InspectionModal
          modalState={inspModal}
          personnel={personnel}
          monthNames={monthNames}
          onClose={() => setInspModal(null)}
          onSaved={(msg) => {
            setInspModal(null);
            notifyRefresh(msg);
          }}
        />
      )}

      {/* ================================================================
          MODAL: UBAH PIC BULETIN & REDAKTUR
         ================================================================ */}
      {bulModal && (
        <BulletinEditModal
          bulletin={bulModal}
          personnel={personnel}
          onClose={() => setBulModal(null)}
          onSaved={(msg) => {
            setBulModal(null);
            notifyRefresh(msg);
          }}
        />
      )}
    </div>
  );
}

/* ----------------------------------------------------------------------------
   SUB-MODALS (Unified 18px Dozen Skin Shell)
   ---------------------------------------------------------------------------- */
function DataServiceModal({ modalState, personnel, onClose, onSaved }) {
  const [form, setForm] = useState(modalState.item);
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState(null);

  const preview = computePreviewSla(form.request_date, form.completed_date);

  const togglePid = (pid) => {
    const cur = form.personnel_ids || [];
    setForm({
      ...form,
      personnel_ids: cur.includes(pid) ? cur.filter((x) => x !== pid) : [...cur, pid],
    });
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    setSaving(true);
    setErr(null);
    try {
      const isEdit = modalState.mode === 'edit';
      const url = isEdit
        ? API_ENDPOINTS.LOGBOOK_DATA_SERVICE_ITEM(form.id)
        : API_ENDPOINTS.LOGBOOK_DATA_SERVICES();
      const res = await authFetch(url, {
        method: isEdit ? 'PUT' : 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          agency_name: form.agency_name,
          request_date: form.request_date,
          data_description: form.data_description,
          completed_date: form.completed_date || null,
          chk_surat_balasan: Boolean(form.chk_surat_balasan),
          chk_identitas_pemohon: Boolean(form.chk_identitas_pemohon),
          chk_skm: Boolean(form.chk_skm),
          chk_logbook_ptsp: Boolean(form.chk_logbook_ptsp),
          personnel_ids: form.personnel_ids || [],
          notes: form.notes || null,
        }),
      });
      if (!res.ok) {
        const b = await res.json().catch(() => ({}));
        throw new Error(b.detail || `HTTP ${res.status}`);
      }
      onSaved(isEdit ? 'Pelayanan data diperbarui.' : 'Pelayanan data baru disimpan.');
    } catch (ex) {
      setErr(ex.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      className="logbook-modal-backdrop"
      role="dialog"
      aria-modal="true"
      onClick={(e) => e.target === e.currentTarget && !saving && onClose()}
    >
      <form className="logbook-modal-shell" onSubmit={handleSubmit}>
        <div className="logbook-modal-header">
          <div>
            <h3 className="logbook-modal-title">
              {modalState.mode === 'edit' ? 'Edit Pelayanan Data' : 'Tambah Pelayanan Data'}
            </h3>
            <p className="logbook-modal-subtitle">
              KPI Utama #11 · SLA ≤ 3 hari kalender = 100%, selebihnya (3/durasi)×100%.
            </p>
          </div>
          <button type="button" className="logbook-modal-close" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <div className="logbook-modal-body">
          {err && <div className="logbook-error-banner">{err}</div>}

          <div className="logbook-form-group">
            <label className="logbook-field-label">Asal Instansi / Perusahaan / Pemohon</label>
            <input
              type="text"
              required
              className="logbook-input"
              value={form.agency_name}
              onChange={(e) => setForm({ ...form, agency_name: e.target.value })}
              placeholder="Contoh: Dinas PUPR Prov. Kepri / PT ..."
            />
          </div>

          <div className="logbook-two-col">
            <div className="logbook-form-group">
              <label className="logbook-field-label">Tanggal Permohonan (TP)</label>
              <input
                type="date"
                required
                className="logbook-input tabular-nums"
                value={form.request_date}
                onChange={(e) => setForm({ ...form, request_date: e.target.value })}
              />
            </div>
            <div className="logbook-form-group">
              <label className="logbook-field-label">Tanggal Terlaksana (TT)</label>
              <input
                type="date"
                className="logbook-input tabular-nums"
                value={form.completed_date || ''}
                onChange={(e) => setForm({ ...form, completed_date: e.target.value })}
              />
            </div>
          </div>

          <div
            className={`logbook-score-preview ${
              preview.score === null
                ? 'tone-neutral'
                : preview.score >= 100
                ? 'tone-emerald'
                : preview.score >= 50
                ? 'tone-amber'
                : 'tone-danger'
            }`}
          >
            <span className="logbook-score-preview-label">Pratinjau SLA Kalender:</span>
            <strong className="tabular-nums">{preview.label}</strong>
          </div>

          <div className="logbook-form-group">
            <label className="logbook-field-label">Jenis, Lokasi &amp; Rentang Waktu Data</label>
            <textarea
              rows={2}
              required
              className="logbook-textarea"
              value={form.data_description}
              onChange={(e) => setForm({ ...form, data_description: e.target.value })}
              placeholder="Contoh: Data Curah Hujan Harian Kota Tanjungpinang 2021–2026"
            />
          </div>

          <div className="logbook-form-group">
            <label className="logbook-field-label">Kelengkapan 4 Berkas Layanan</label>
            <div className="logbook-check-grid">
              {[
                { key: 'chk_surat_balasan', label: 'Surat Balasan' },
                { key: 'chk_identitas_pemohon', label: 'Identitas Pemohon' },
                { key: 'chk_skm', label: 'SKM' },
                { key: 'chk_logbook_ptsp', label: 'Logbook PTSP' },
              ].map((c) => (
                <label key={c.key} className="logbook-checkbox-row">
                  <input
                    type="checkbox"
                    checked={Boolean(form[c.key])}
                    onChange={(e) => setForm({ ...form, [c.key]: e.target.checked })}
                  />
                  <span>{c.label}</span>
                </label>
              ))}
            </div>
          </div>

          <div className="logbook-form-group">
            <label className="logbook-field-label">Petugas Pelaksana</label>
            <div className="logbook-personnel-grid">
              {personnel.map((p) => (
                <button
                  key={p.id}
                  type="button"
                  className={`logbook-person-chip ${
                    (form.personnel_ids || []).includes(p.id) ? 'selected' : ''
                  }`}
                  onClick={() => togglePid(p.id)}
                >
                  {p.short_name}
                </button>
              ))}
            </div>
          </div>
        </div>

        <div className="logbook-modal-footer">
          <div />
          <div className="logbook-modal-footer-right">
            <button type="button" className="ds-btn-secondary" onClick={onClose} disabled={saving}>
              Batal
            </button>
            <button type="submit" className="ds-btn-primary" disabled={saving}>
              <CheckCircle2 size={14} />
              <span>{saving ? 'Menyimpan...' : 'Simpan'}</span>
            </button>
          </div>
        </div>
      </form>
    </div>
  );
}

function ExternalActivityModal({ modalState, personnel, onClose, onSaved }) {
  const [form, setForm] = useState(modalState.item);
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState(null);
  const checks = CHECKLIST_LABELS[modalState.type] || [];

  const togglePid = (pid) => {
    const cur = form.personnel_ids || [];
    setForm({
      ...form,
      personnel_ids: cur.includes(pid) ? cur.filter((x) => x !== pid) : [...cur, pid],
    });
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    setSaving(true);
    setErr(null);
    try {
      const isEdit = modalState.mode === 'edit';
      const url = isEdit
        ? API_ENDPOINTS.LOGBOOK_EXTERNAL_ACTIVITY_ITEM(form.id)
        : API_ENDPOINTS.LOGBOOK_EXTERNAL_ACTIVITIES();
      const res = await authFetch(url, {
        method: isEdit ? 'PUT' : 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          activity_type: modalState.type,
          activity_date: form.activity_date,
          end_date: form.end_date || null,
          title: form.title,
          topic: form.topic || '',
          organizer: form.organizer || '',
          checklist: form.checklist || {},
          personnel_ids: form.personnel_ids || [],
          evidence_note: form.evidence_note || null,
        }),
      });
      if (!res.ok) {
        const b = await res.json().catch(() => ({}));
        throw new Error(b.detail || `HTTP ${res.status}`);
      }
      onSaved(isEdit ? 'Kegiatan diperbarui.' : 'Kegiatan baru disimpan.');
    } catch (ex) {
      setErr(ex.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      className="logbook-modal-backdrop"
      role="dialog"
      aria-modal="true"
      onClick={(e) => e.target === e.currentTarget && !saving && onClose()}
    >
      <form className="logbook-modal-shell" onSubmit={handleSubmit}>
        <div className="logbook-modal-header">
          <div>
            <h3 className="logbook-modal-title">
              {modalState.mode === 'edit' ? 'Edit' : 'Tambah'} {modalState.type}
            </h3>
          </div>
          <button type="button" className="logbook-modal-close" onClick={onClose}>
            <X size={16} />
          </button>
        </div>
        <div className="logbook-modal-body">
          {err && <div className="logbook-error-banner">{err}</div>}
          <div className="logbook-two-col">
            <div className="logbook-form-group">
              <label className="logbook-field-label">Tanggal Mulai</label>
              <input
                type="date"
                required
                className="logbook-input tabular-nums"
                value={form.activity_date}
                onChange={(e) => setForm({ ...form, activity_date: e.target.value })}
              />
            </div>
            <div className="logbook-form-group">
              <label className="logbook-field-label">Tanggal Selesai (Opsional)</label>
              <input
                type="date"
                className="logbook-input tabular-nums"
                value={form.end_date || ''}
                onChange={(e) => setForm({ ...form, end_date: e.target.value })}
              />
            </div>
          </div>

          <div className="logbook-form-group">
            <label className="logbook-field-label">Nama Kegiatan</label>
            <input
              type="text"
              required
              className="logbook-input"
              value={form.title}
              onChange={(e) => setForm({ ...form, title: e.target.value })}
            />
          </div>

          <div className="logbook-two-col">
            <div className="logbook-form-group">
              <label className="logbook-field-label">Topik / Materi</label>
              <input
                type="text"
                className="logbook-input"
                value={form.topic || ''}
                onChange={(e) => setForm({ ...form, topic: e.target.value })}
              />
            </div>
            <div className="logbook-form-group">
              <label className="logbook-field-label">Penyelenggara</label>
              <input
                type="text"
                className="logbook-input"
                value={form.organizer || ''}
                onChange={(e) => setForm({ ...form, organizer: e.target.value })}
              />
            </div>
          </div>

          <div className="logbook-form-group">
            <label className="logbook-field-label">Kelengkapan Berkas</label>
            <div className="logbook-check-grid">
              {checks.map((c) => (
                <label key={c.key} className="logbook-checkbox-row">
                  <input
                    type="checkbox"
                    checked={Boolean(form.checklist?.[c.key])}
                    onChange={(e) =>
                      setForm({
                        ...form,
                        checklist: { ...(form.checklist || {}), [c.key]: e.target.checked },
                      })
                    }
                  />
                  <span>{c.label}</span>
                </label>
              ))}
            </div>
          </div>

          <div className="logbook-form-group">
            <label className="logbook-field-label">Petugas Pelaksana</label>
            <div className="logbook-personnel-grid">
              {personnel.map((p) => (
                <button
                  key={p.id}
                  type="button"
                  className={`logbook-person-chip ${
                    (form.personnel_ids || []).includes(p.id) ? 'selected' : ''
                  }`}
                  onClick={() => togglePid(p.id)}
                >
                  {p.short_name}
                </button>
              ))}
            </div>
          </div>
        </div>
        <div className="logbook-modal-footer">
          <div />
          <div className="logbook-modal-footer-right">
            <button type="button" className="ds-btn-secondary" onClick={onClose} disabled={saving}>
              Batal
            </button>
            <button type="submit" className="ds-btn-primary" disabled={saving}>
              <CheckCircle2 size={14} />
              <span>{saving ? 'Menyimpan...' : 'Simpan'}</span>
            </button>
          </div>
        </div>
      </form>
    </div>
  );
}

function InspectionModal({ modalState, personnel, monthNames, onClose, onSaved }) {
  const [form, setForm] = useState(modalState.item);
  const [newStationSelect, setNewStationSelect] = useState(PHK_BINTAN_17_STATIONS[0]);
  const [newStationCustom, setNewStationCustom] = useState('');
  const [newTaskText, setNewTaskText] = useState('Pemeriksaan rutin pos hujan');
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState(null);
  const isEdit = modalState.mode === 'edit';

  const syncLocationsFromWorkItems = (items) => {
    const seen = new Set();
    const out = [];
    (items || []).forEach((w) => {
      const s = String(w?.station || '').trim();
      if (s && !seen.has(s)) {
        seen.add(s);
        out.push(s);
      }
    });
    return out;
  };

  const toggleWorkItem = (idx) => {
    const next = (form.work_items || []).map((w, i) => (i === idx ? { ...w, done: !w.done } : w));
    setForm({ ...form, work_items: next, locations: syncLocationsFromWorkItems(next) });
  };

  const updateWorkItemField = (idx, field, value) => {
    const next = (form.work_items || []).map((w, i) =>
      i === idx ? { ...w, [field]: value } : w
    );
    setForm({ ...form, work_items: next, locations: syncLocationsFromWorkItems(next) });
  };

  const removeWorkItem = (idx) => {
    const next = (form.work_items || []).filter((_, i) => i !== idx);
    setForm({ ...form, work_items: next, locations: syncLocationsFromWorkItems(next) });
  };

  const handleAddWorkItem = () => {
    const stationName =
      newStationSelect === '__CUSTOM__'
        ? newStationCustom.trim()
        : newStationSelect;
    if (!stationName) return;
    const task = newTaskText.trim() || 'Pemeriksaan rutin pos hujan';
    const next = [...(form.work_items || []), { station: stationName, task, done: false }];
    setForm({ ...form, work_items: next, locations: syncLocationsFromWorkItems(next) });
    setNewStationCustom('');
    setNewTaskText('Pemeriksaan rutin pos hujan');
  };

  const togglePid = (pid) => {
    const cur = form.tim_api_personnel_ids || [];
    setForm({
      ...form,
      tim_api_personnel_ids: cur.includes(pid) ? cur.filter((x) => x !== pid) : [...cur, pid],
    });
  };

  const handleSave = async (e) => {
    e.preventDefault();
    setSaving(true);
    setErr(null);
    try {
      const workItemsClean = (form.work_items || [])
        .map((w) => ({
          station: String(w.station || '').trim(),
          task: String(w.task || '').trim() || 'Pemeriksaan rutin pos hujan',
          done: Boolean(w.done),
        }))
        .filter((w) => w.station);
      const locsClean = syncLocationsFromWorkItems(workItemsClean);
      const url = isEdit
        ? API_ENDPOINTS.LOGBOOK_INSPECTION_ITEM(form.id)
        : API_ENDPOINTS.LOGBOOK_INSPECTIONS();
      const res = await authFetch(url, {
        method: isEdit ? 'PUT' : 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          year: Number(form.year),
          month: Number(form.month),
          inspection_type: form.inspection_type,
          title: form.title,
          scheduled_date: form.scheduled_date || null,
          completed_date: form.completed_date || null,
          locations: locsClean,
          work_items: workItemsClean,
          assigned_team_text: form.assigned_team_text || '',
          tim_api_personnel_ids: form.tim_api_personnel_ids || [],
          chk_surat_tugas: Boolean(form.chk_surat_tugas),
          chk_laporan_inspeksi: Boolean(form.chk_laporan_inspeksi),
          status: form.status,
          notes: form.notes || null,
        }),
      });
      if (!res.ok) {
        const b = await res.json().catch(() => ({}));
        throw new Error(b.detail || `HTTP ${res.status}`);
      }
      onSaved('Jadwal & progres inspeksi PHK disimpan.');
    } catch (ex) {
      setErr(ex.message);
    } finally {
      setSaving(false);
    }
  };

  const handleParaf = async () => {
    if (!isEdit) return;
    setSaving(true);
    try {
      const nextStatus = form.paraf_status === 'APPROVED' ? 'PENDING' : 'APPROVED';
      const ketua = personnel.find((p) => p.role === 'ketua_tim');
      const res = await authFetch(API_ENDPOINTS.LOGBOOK_INSPECTION_PARAF(form.id), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          paraf_status: nextStatus,
          paraf_by_id: nextStatus === 'APPROVED' ? ketua?.id || null : null,
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      onSaved(nextStatus === 'APPROVED' ? 'Inspeksi PHK diparaf (Disetujui).' : 'Paraf dibatalkan.');
    } catch (ex) {
      setErr(ex.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      className="logbook-modal-backdrop"
      role="dialog"
      aria-modal="true"
      onClick={(e) => e.target === e.currentTarget && !saving && onClose()}
    >
      <form className="logbook-modal-shell logbook-modal-lg" onSubmit={handleSave}>
        <div className="logbook-modal-header">
          <div>
            <h3 className="logbook-modal-title">
              {isEdit ? 'Edit Jadwal & Progres Inspeksi PHK' : 'Tambah Inspeksi PHK Ad-Hoc'}
            </h3>
            <p className="logbook-modal-subtitle">
              Ubah bulan/tanggal, rute pos hujan, item pekerjaan, dan petugas lapangan secara fleksibel.
            </p>
          </div>
          <button type="button" className="logbook-modal-close" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <div className="logbook-modal-body">
          {err && <div className="logbook-error-banner">{err}</div>}

          <div className="logbook-form-group">
            <label className="logbook-field-label">Judul Inspeksi</label>
            <input
              type="text"
              required
              className="logbook-input"
              value={form.title || ''}
              onChange={(e) => setForm({ ...form, title: e.target.value })}
            />
          </div>

          <div className="logbook-three-col">
            <div className="logbook-form-group">
              <label className="logbook-field-label">Jenis Inspeksi</label>
              <select
                className="logbook-input"
                value={form.inspection_type || 'RUTIN'}
                onChange={(e) => setForm({ ...form, inspection_type: e.target.value })}
              >
                <option value="KHUSUS">Kegiatan Khusus</option>
                <option value="RUTIN">Inspeksi Rutin</option>
                <option value="ADHOC">Inspeksi Ad-Hoc</option>
              </select>
            </div>
            <div className="logbook-form-group">
              <label className="logbook-field-label">Bulan Pelaksanaan</label>
              <select
                className="logbook-input"
                value={Number(form.month || 1)}
                onChange={(e) => setForm({ ...form, month: Number(e.target.value) })}
              >
                {monthNames.map((mName, idx) => (
                  <option key={mName} value={idx + 1}>
                    {mName}
                  </option>
                ))}
              </select>
            </div>
            <div className="logbook-form-group">
              <label className="logbook-field-label">Status Pelaksanaan</label>
              <select
                className="logbook-input"
                value={form.status || 'TERJADWAL'}
                onChange={(e) => setForm({ ...form, status: e.target.value })}
              >
                <option value="TERJADWAL">TERJADWAL</option>
                <option value="PROSES">PROSES</option>
                <option value="SELESAI">SELESAI</option>
              </select>
            </div>
          </div>

          <div className="logbook-two-col">
            <div className="logbook-form-group">
              <label className="logbook-field-label">Tanggal Rencana / Jadwal</label>
              <input
                type="date"
                className="logbook-input tabular-nums"
                value={form.scheduled_date || ''}
                onChange={(e) => setForm({ ...form, scheduled_date: e.target.value })}
              />
            </div>
            <div className="logbook-form-group">
              <label className="logbook-field-label">Tanggal Selesai</label>
              <input
                type="date"
                className="logbook-input tabular-nums"
                value={form.completed_date || ''}
                onChange={(e) => setForm({ ...form, completed_date: e.target.value })}
              />
            </div>
          </div>

          <div className="logbook-form-group">
            <label className="logbook-field-label">Tim Petugas Lintas Bidang (Teks Lengkap)</label>
            <input
              type="text"
              className="logbook-input"
              value={form.assigned_team_text || ''}
              onChange={(e) => setForm({ ...form, assigned_team_text: e.target.value })}
              placeholder="Contoh: Ade Nova Fitrianto, T. Monika Saragih, Robbi Akbar Anugrah..."
            />
          </div>

          <div className="logbook-form-group">
            <label className="logbook-field-label">Personel Tim API Terlibat (Otomatis Dihitung di SKP)</label>
            <div className="logbook-personnel-grid">
              {personnel.map((p) => (
                <button
                  key={p.id}
                  type="button"
                  className={`logbook-person-chip ${
                    (form.tim_api_personnel_ids || []).includes(p.id) ? 'selected' : ''
                  }`}
                  onClick={() => togglePid(p.id)}
                >
                  {p.short_name}
                </button>
              ))}
            </div>
          </div>

          {/* Flexible Station & Work Items Editor */}
          <div className="logbook-form-group">
            <label className="logbook-field-label">
              Pos Hujan &amp; Item Pekerjaan ({(form.work_items || []).filter((w) => w.done).length}/
              {(form.work_items || []).length} selesai)
            </label>
            <div className="logbook-workitems-list">
              {(form.work_items || []).map((w, idx) => {
                const inPreset = PHK_BINTAN_17_STATIONS.includes(w.station);
                return (
                  <div key={`${idx}-${w.station}`} className="logbook-workitem-edit-row">
                    <input
                      type="checkbox"
                      checked={Boolean(w.done)}
                      onChange={() => toggleWorkItem(idx)}
                      title="Tandai item selesai"
                    />
                    <select
                      className="logbook-input logbook-wi-station"
                      value={inPreset ? w.station : '__CUSTOM__'}
                      onChange={(e) => {
                        const val = e.target.value;
                        if (val !== '__CUSTOM__') updateWorkItemField(idx, 'station', val);
                      }}
                    >
                      {PHK_BINTAN_17_STATIONS.map((st) => (
                        <option key={st} value={st}>
                          {st}
                        </option>
                      ))}
                      {!inPreset && <option value="__CUSTOM__">{w.station || 'Kustom'}</option>}
                    </select>
                    <input
                      type="text"
                      className="logbook-input logbook-wi-task"
                      value={w.task || ''}
                      onChange={(e) => updateWorkItemField(idx, 'task', e.target.value)}
                      placeholder="Uraian pekerjaan di pos..."
                    />
                    <button
                      type="button"
                      className="logbook-action-btn danger"
                      onClick={() => removeWorkItem(idx)}
                      title="Hapus pos/item ini"
                    >
                      <Trash2 size={13} />
                    </button>
                  </div>
                );
              })}
            </div>

            {/* Add New Station + Work Item Row */}
            <div className="logbook-workitem-add-row">
              <select
                className="logbook-input logbook-wi-station"
                value={newStationSelect}
                onChange={(e) => setNewStationSelect(e.target.value)}
              >
                {PHK_BINTAN_17_STATIONS.map((st) => (
                  <option key={st} value={st}>
                    {st}
                  </option>
                ))}
                <option value="__CUSTOM__">+ Pos Lainnya (Kustom)...</option>
              </select>
              {newStationSelect === '__CUSTOM__' && (
                <input
                  type="text"
                  className="logbook-input logbook-wi-custom"
                  value={newStationCustom}
                  onChange={(e) => setNewStationCustom(e.target.value)}
                  placeholder="Nama pos kustom..."
                />
              )}
              <input
                type="text"
                className="logbook-input logbook-wi-task"
                value={newTaskText}
                onChange={(e) => setNewTaskText(e.target.value)}
                placeholder="Item pekerjaan..."
              />
              <button
                type="button"
                className="ds-btn-secondary"
                onClick={handleAddWorkItem}
              >
                <Plus size={13} />
                <span>Tambah Pos</span>
              </button>
            </div>
          </div>

          <div className="logbook-check-grid">
            <label className="logbook-checkbox-row">
              <input
                type="checkbox"
                checked={Boolean(form.chk_surat_tugas)}
                onChange={(e) => setForm({ ...form, chk_surat_tugas: e.target.checked })}
              />
              <span>Surat Tugas Tersedia</span>
            </label>
            <label className="logbook-checkbox-row">
              <input
                type="checkbox"
                checked={Boolean(form.chk_laporan_inspeksi)}
                onChange={(e) => setForm({ ...form, chk_laporan_inspeksi: e.target.checked })}
              />
              <span>Laporan Inspeksi Selesai</span>
            </label>
          </div>

          <div className="logbook-form-group">
            <label className="logbook-field-label">Catatan Lapangan (Opsional)</label>
            <textarea
              rows={2}
              className="logbook-textarea"
              value={form.notes || ''}
              onChange={(e) => setForm({ ...form, notes: e.target.value })}
              placeholder="Catatan perubahan rute, kondisi alat, atau koordinasi pengamat..."
            />
          </div>
        </div>

        <div className="logbook-modal-footer">
          <div className="logbook-modal-footer-left">
            {isEdit && (
              <button
                type="button"
                className="ds-btn-secondary logbook-paraf-approve-btn"
                onClick={handleParaf}
                disabled={saving}
              >
                <ShieldCheck size={14} />
                <span>{form.paraf_status === 'APPROVED' ? 'Batalkan Paraf' : 'Paraf Setujui'}</span>
              </button>
            )}
          </div>
          <div className="logbook-modal-footer-right">
            <button type="button" className="ds-btn-secondary" onClick={onClose} disabled={saving}>
              Batal
            </button>
            <button type="submit" className="ds-btn-primary" disabled={saving}>
              <CheckCircle2 size={14} />
              <span>{saving ? 'Menyimpan...' : 'Simpan Perubahan'}</span>
            </button>
          </div>
        </div>
      </form>
    </div>
  );
}

function BulletinEditModal({ bulletin, personnel, onClose, onSaved }) {
  const isPresetPpac = PPAC_2027_ROSTER.includes(bulletin.pic_ppac_name);
  const [picApiId, setPicApiId] = useState(String(bulletin.pic_api_id || ''));
  const [ppacChoice, setPpacChoice] = useState(isPresetPpac ? bulletin.pic_ppac_name : '__CUSTOM__');
  const [ppacCustom, setPpacCustom] = useState(isPresetPpac ? '' : bulletin.pic_ppac_name || '');
  const [redaktur1, setRedaktur1] = useState(bulletin.redaktur_1 || 'Atikah Rozanah Niri');
  const [redaktur2, setRedaktur2] = useState(bulletin.redaktur_2 || 'Hayu Nur Mahron');
  const [notes, setNotes] = useState(bulletin.notes || '');
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState(null);

  const handleSubmit = async (e) => {
    e.preventDefault();
    const resolvedPpac = ppacChoice === '__CUSTOM__' ? ppacCustom.trim() : ppacChoice;
    if (!resolvedPpac) {
      setErr('Nama PIC Tim PPAC wajib diisi.');
      return;
    }
    setSaving(true);
    setErr(null);
    try {
      const res = await authFetch(API_ENDPOINTS.LOGBOOK_BULLETIN_ITEM(bulletin.id), {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          pic_api_id: Number(picApiId),
          pic_ppac_name: resolvedPpac,
          redaktur_1: redaktur1.trim(),
          redaktur_2: redaktur2.trim(),
          notes: notes.trim() || null,
        }),
      });
      if (!res.ok) {
        const b = await res.json().catch(() => ({}));
        throw new Error(b.detail || `HTTP ${res.status}`);
      }
      onSaved(`PIC Buletin ${bulletin.month_label} ${bulletin.year} berhasil diperbarui.`);
    } catch (ex) {
      setErr(ex.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      className="logbook-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Ubah PIC Buletin"
      onClick={(e) => e.target === e.currentTarget && !saving && onClose()}
    >
      <form className="logbook-modal-shell" onSubmit={handleSubmit}>
        <div className="logbook-modal-header">
          <div>
            <h3 className="logbook-modal-title">
              Ubah PIC &amp; Detail Buletin — {bulletin.month_label} {bulletin.year}
            </h3>
            <p className="logbook-modal-subtitle">
              Perubahan PIC dan Redaktur tersimpan permanen tanpa tertimpa jadwal awal saat restart.
            </p>
          </div>
          <button type="button" className="logbook-modal-close" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <div className="logbook-modal-body">
          {err && <div className="logbook-error-banner">{err}</div>}

          <div className="logbook-form-group">
            <label className="logbook-field-label">PIC Tim API</label>
            <select
              className="logbook-input"
              value={picApiId}
              onChange={(e) => setPicApiId(e.target.value)}
              required
            >
              {personnel.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.full_name} ({p.short_name})
                </option>
              ))}
            </select>
          </div>

          <div className="logbook-form-group">
            <label className="logbook-field-label">PIC Tim PPAC</label>
            <select
              className="logbook-input"
              value={ppacChoice}
              onChange={(e) => setPpacChoice(e.target.value)}
            >
              {PPAC_2027_ROSTER.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
              <option value="__CUSTOM__">Lainnya (Ketik Nama Manual)...</option>
            </select>
            {ppacChoice === '__CUSTOM__' && (
              <input
                type="text"
                required
                className="logbook-input mt-2"
                value={ppacCustom}
                onChange={(e) => setPpacCustom(e.target.value)}
                placeholder="Masukkan nama staf Tim PPAC pengganti..."
              />
            )}
          </div>

          <div className="logbook-two-col">
            <div className="logbook-form-group">
              <label className="logbook-field-label">Redaktur 1</label>
              <input
                type="text"
                required
                className="logbook-input"
                value={redaktur1}
                onChange={(e) => setRedaktur1(e.target.value)}
              />
            </div>
            <div className="logbook-form-group">
              <label className="logbook-field-label">Redaktur 2</label>
              <input
                type="text"
                required
                className="logbook-input"
                value={redaktur2}
                onChange={(e) => setRedaktur2(e.target.value)}
              />
            </div>
          </div>

          <div className="logbook-form-group">
            <label className="logbook-field-label">Catatan (Opsional)</label>
            <textarea
              rows={2}
              className="logbook-textarea"
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="Misal: Pertukaran jadwal PIC dengan dinas luar..."
            />
          </div>
        </div>

        <div className="logbook-modal-footer">
          <div />
          <div className="logbook-modal-footer-right">
            <button type="button" className="ds-btn-secondary" onClick={onClose} disabled={saving}>
              Batal
            </button>
            <button type="submit" className="ds-btn-primary" disabled={saving}>
              <CheckCircle2 size={14} />
              <span>{saving ? 'Menyimpan...' : 'Simpan Perubahan'}</span>
            </button>
          </div>
        </div>
      </form>
    </div>
  );
}
