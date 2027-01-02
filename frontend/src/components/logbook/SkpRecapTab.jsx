import React, { useState, useMemo } from 'react';
import { Download, Award, Info } from 'lucide-react';
import { buildDescendingYears } from '../../utils/wibTime';

const YEAR_OPTIONS = buildDescendingYears({ minYear: 2025, futurePadding: 2 }).reverse();
const MONTH_SHORT = ['Jan', 'Feb', 'Mar', 'Apr', 'Mei', 'Jun', 'Jul', 'Agu', 'Sep', 'Okt', 'Nov', 'Des'];
const CAT_FILTERS = [
  { id: 'ALL', label: 'Semua' },
  { id: 'HARIAN', label: 'Harian' },
  { id: 'DASARIAN', label: 'Dasarian' },
  { id: 'BULANAN', label: 'Bulanan' },
  { id: 'MUSIMAN', label: 'Musiman' },
  { id: 'TAMBAHAN', label: 'Tambahan' },
];

export default function SkpRecapTab({
  year,
  onChangeYear,
  personnelId,
  onChangePersonnelId,
  skpData,
  loading,
  exportingExcel,
  onExportExcel,
}) {
  const [catFilter, setCatFilter] = useState('ALL');
  const personnel = skpData?.personnel || [];
  const rows = skpData?.rows || [];
  const totals = skpData?.totals || null;

  const filteredRows = useMemo(() => {
    if (catFilter === 'ALL') return rows;
    return rows.filter((r) => r.category === catFilter);
  }, [rows, catFilter]);

  return (
    <div className="logbook-skp-section">
      {/* Toolbar (sole tinted primary CTA: Unduh Excel Logbook & SKP) */}
      <section className="ds-card logbook-toolbar-card">
        <div className="logbook-toolbar-row">
          <div className="logbook-toolbar-actions">
            <select
              className="logbook-select tabular-nums"
              value={year}
              onChange={(e) => onChangeYear(Number(e.target.value))}
              aria-label="Pilih Tahun SKP"
            >
              {YEAR_OPTIONS.map((y) => (
                <option key={y} value={y}>
                  Tahun {y}
                </option>
              ))}
            </select>

            <select
              className="logbook-select"
              value={personnelId}
              onChange={(e) => onChangePersonnelId(e.target.value)}
              aria-label="Filter Personel SKP"
            >
              <option value="ALL">Semua Tim API (Gabungan)</option>
              {personnel.map((p) => (
                <option key={p.id} value={String(p.id)}>
                  {p.full_name}
                </option>
              ))}
            </select>
          </div>

          <button
            type="button"
            className="ds-btn-primary"
            onClick={onExportExcel}
            disabled={exportingExcel}
          >
            <Download size={14} />
            <span>{exportingExcel ? 'Menyiapkan Excel...' : 'Unduh Excel Logbook & SKP (.xlsx)'}</span>
          </button>
        </div>

        <div className="logbook-toolbar-row">
          <div className="ds-segmented" role="tablist" aria-label="Filter Kategori SKP">
            {CAT_FILTERS.map((opt) => (
              <button
                key={opt.id}
                type="button"
                role="tab"
                aria-selected={catFilter === opt.id}
                className={`ds-segmented-btn ${catFilter === opt.id ? 'active' : ''}`}
                onClick={() => setCatFilter(opt.id)}
              >
                {opt.label}
              </button>
            ))}
          </div>

          <span className="logbook-skp-note">
            <Info size={13} />
            <span>
              Pengumpulan data Fklim (BUL_02) menerapkan pengali <strong>×6</strong> per laporan bulanan sesuai target <code>6x12</code>.
            </span>
          </span>
        </div>
      </section>

      {/* 35-Row SKP Matrix Table */}
      <section className="ds-card logbook-table-card">
        <div className="logbook-card-header-bar">
          <div>
            <h3 className="logbook-card-title">
              Rekap Capaian SKP &amp; e-Kinerja ({year})
            </h3>
            <p className="logbook-card-hint tabular-nums">
              Menampilkan {filteredRows.length} dari {rows.length} indikator kinerja (28 rutin + 7 tambahan).
            </p>
          </div>
        </div>

        <div className="logbook-table-scroll">
          <table className="logbook-skp-table">
            <thead>
              <tr>
                <th>No</th>
                <th>Kategori</th>
                <th className="logbook-sticky-col logbook-col-desc">Deskripsi Kegiatan</th>
                <th>Target</th>
                <th className="logbook-col-evidence">Bukti Dukung</th>
                {MONTH_SHORT.map((m) => (
                  <th key={m} className="logbook-col-skp-num">
                    {m}
                  </th>
                ))}
                <th className="logbook-col-skp-tw">TW1</th>
                <th className="logbook-col-skp-tw">TW2</th>
                <th className="logbook-col-skp-tw">TW3</th>
                <th className="logbook-col-skp-tw">TW4</th>
                <th className="logbook-col-skp-thn">THN</th>
              </tr>
            </thead>
            <tbody>
              {loading && rows.length === 0 ? (
                <tr>
                  <td colSpan={22} className="logbook-empty-state">
                    Memuat rekap SKP...
                  </td>
                </tr>
              ) : (
                filteredRows.map((r) => (
                  <tr key={r.code}>
                    <td className="tabular-nums">{r.no}</td>
                    <td>
                      <span className="logbook-cat-pill">{r.category}</span>
                    </td>
                    <td className="logbook-sticky-col logbook-cell-desc">
                      <span className="logbook-desc-text">
                        {r.description}
                        {r.is_kpi_utama && (
                          <span className="logbook-kpi-badge">
                            <Award size={10} /> KPI
                          </span>
                        )}
                        {r.skp_multiplier > 1 && (
                          <span className="logbook-mult-badge tabular-nums">×{r.skp_multiplier}</span>
                        )}
                      </span>
                    </td>
                    <td className="tabular-nums">{r.target}</td>
                    <td className="logbook-cell-evidence">{r.evidence_hint}</td>
                    {MONTH_SHORT.map((_, idx) => {
                      const val = r.months[String(idx + 1)] || 0;
                      return (
                        <td
                          key={`${r.code}-${idx + 1}`}
                          className={`tabular-nums ${val === 0 ? 'logbook-zero-cell' : ''}`}
                        >
                          {val}
                        </td>
                      );
                    })}
                    <td className="logbook-cell-tw tabular-nums">{r.tw1}</td>
                    <td className="logbook-cell-tw tabular-nums">{r.tw2}</td>
                    <td className="logbook-cell-tw tabular-nums">{r.tw3}</td>
                    <td className="logbook-cell-tw tabular-nums">{r.tw4}</td>
                    <td className="logbook-cell-thn tabular-nums">
                      <strong>{r.thn}</strong>
                    </td>
                  </tr>
                ))
              )}

              {totals && catFilter === 'ALL' && (
                <tr className="logbook-skp-total-row">
                  <td colSpan={2}>
                    <strong>TOTAL</strong>
                  </td>
                  <td className="logbook-sticky-col logbook-cell-desc">
                    <strong>Jumlah Keseluruhan Output SKP ({year})</strong>
                  </td>
                  <td colSpan={2} />
                  {MONTH_SHORT.map((_, idx) => (
                    <td key={`tot-${idx + 1}`} className="tabular-nums">
                      <strong>{totals.months[String(idx + 1)] || 0}</strong>
                    </td>
                  ))}
                  <td className="logbook-cell-tw tabular-nums">
                    <strong>{totals.tw1}</strong>
                  </td>
                  <td className="logbook-cell-tw tabular-nums">
                    <strong>{totals.tw2}</strong>
                  </td>
                  <td className="logbook-cell-tw tabular-nums">
                    <strong>{totals.tw3}</strong>
                  </td>
                  <td className="logbook-cell-tw tabular-nums">
                    <strong>{totals.tw4}</strong>
                  </td>
                  <td className="logbook-cell-thn tabular-nums">
                    <strong>{totals.thn}</strong>
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
