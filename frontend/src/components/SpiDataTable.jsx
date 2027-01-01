import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  Calendar,
  ChevronLeft,
  ChevronRight,
  ChevronsLeft,
  ChevronsRight,
  Search,
  RotateCcw,
  Download,
  Activity,
  AlertCircle,
  Layers,
  SlidersHorizontal,
  Table as TableIcon,
  Edit3,
  Cpu
} from 'lucide-react';
import { API_ENDPOINTS, authFetch } from '../config';
import { formatDateIndo } from '../utils/formatters';

export default function SpiDataTable({
  refreshTrigger = 0,
  preferredView = null,
  onOpenDownload,
  onOpenManagement,
  onOpenGenerator,
}) {
  // Data Source Switch: 'OBS' (Analisis Observasi) | 'FORECAST' (Prediksi SPI ECMWF)
  const [sourceMode, setSourceMode] = useState('OBS');
  const [selectedVintage, setSelectedVintage] = useState('');

  // Main Switches: Period Type & Timescale
  const [periodType, setPeriodType] = useState('DASARIAN'); // 'DASARIAN' | 'DAILY' | 'BULANAN'
  const [timescale, setTimescale] = useState('30D'); // '30D' | '90D' | '1M' | '3M'

  // Table Data State
  const [columns, setColumns] = useState([]);
  const [rows, setRows] = useState([]);
  const [meta, setMeta] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  // Filters State
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');
  const [stationSearch, setStationSearch] = useState('');
  const [order, setOrder] = useState('desc'); // 'desc' | 'asc'

  // Pagination State
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(30);

  // Sync table view automatically when Generator SPI commits new OBS or Prediksi SPI results
  useEffect(() => {
    if (!preferredView || !preferredView.nonce) return;
    if (preferredView.source) setSourceMode(preferredView.source);
    if (preferredView.periodType) setPeriodType(preferredView.periodType);
    if (preferredView.timescale) setTimescale(preferredView.timescale);
    if (preferredView.vintage !== undefined) setSelectedVintage(preferredView.vintage || '');
    setPage(1);
  }, [preferredView]);

  // Fetch SPI Data
  const fetchSpiData = useCallback(() => {
    setLoading(true);
    setError(null);

    const params = {
      period_type: periodType,
      timescale: timescale,
      page,
      page_size: pageSize,
      order,
    };

    if (startDate) params.start_date = startDate;
    if (endDate) params.end_date = endDate;

    let url;
    if (sourceMode === 'FORECAST') {
      if (selectedVintage) params.vintage = selectedVintage;
      url = API_ENDPOINTS.SPI_FORECAST(params);
    } else {
      params.source = 'OBS';
      url = API_ENDPOINTS.SPI_DATA(params);
    }

    authFetch(url)
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}: Gagal memuat data SPI`);
        return res.json();
      })
      .then((data) => {
        setColumns(data.columns || []);
        setRows(data.data || []);
        setMeta(data.meta || null);
      })
      .catch((err) => {
        console.error('Failed to fetch SPI data:', err);
        setError('Gagal memuat dataset SPI dari server.');
      })
      .finally(() => {
        setLoading(false);
      });
  }, [sourceMode, selectedVintage, periodType, timescale, page, pageSize, order, startDate, endDate]);

  // Trigger fetch on parameter change or non-remounting refreshTrigger increment
  useEffect(() => {
    fetchSpiData();
  }, [fetchSpiData, refreshTrigger]);

  const handleSwitchSourceMode = (nextSource) => {
    if (nextSource === sourceMode) return;
    setSourceMode(nextSource);
    setSelectedVintage('');
    if (nextSource === 'FORECAST' && periodType === 'DAILY') {
      setPeriodType('DASARIAN');
      setTimescale((prev) => (prev === '90D' || prev === '3M' ? '90D' : '30D'));
    }
    setPage(1);
  };

  // Reset page when switching mode or dates
  const handleSwitchPeriodType = (newType) => {
    if (sourceMode === 'FORECAST' && newType === 'DAILY') return;
    if (newType !== periodType) {
      setPeriodType(newType);
      setSelectedVintage('');
      if (newType === 'BULANAN') {
        setTimescale((prev) => (prev === '90D' || prev === '3M' ? '3M' : '1M'));
      } else {
        setTimescale((prev) => (prev === '3M' || prev === '90D' ? '90D' : '30D'));
      }
      setPage(1);
    }
  };

  const handleSwitchTimescale = (newScale) => {
    if (newScale !== timescale) {
      setTimescale(newScale);
      setSelectedVintage('');
      setPage(1);
    }
  };

  const handleResetFilters = () => {
    setStartDate('');
    setEndDate('');
    setStationSearch('');
    setOrder('desc');
    setPage(1);
  };

  // Filter columns client-side based on station search
  const visibleColumns = useMemo(() => {
    if (!stationSearch.trim()) return columns;
    const q = stationSearch.toLowerCase().trim();
    return columns.filter(
      (c) =>
        c.station_name.toLowerCase().includes(q) ||
        c.station_id.toLowerCase().includes(q) ||
        (c.kabupaten && c.kabupaten.toLowerCase().includes(q))
    );
  }, [columns, stationSearch]);

  // Format cell value and color classification
  const formatPeriodDate = (dt, type, label) => {
    if (label && !label.includes('1970')) return label;
    if (!dt || dt.startsWith('1970')) return '-';
    if (type === 'BULANAN') {
      try {
        const parts = dt.split('-');
        if (parts.length >= 2) {
          const months = [
            'Januari', 'Februari', 'Maret', 'April', 'Mei', 'Juni',
            'Juli', 'Agustus', 'September', 'Oktober', 'November', 'Desember'
          ];
          const mIdx = parseInt(parts[1], 10) - 1;
          return `${months[mIdx] || parts[1]} ${parts[0]}`;
        }
      } catch {
        // fallback
      }
    }
    return formatDateIndo(dt);
  };

  const renderSpiCell = (val, isArg) => {
    if (isArg) {
      return (
        <span className="spi-cell spi-cell-arg" title="Data SPI tidak tersedia">
          — / Tidak tersedia
        </span>
      );
    }
    if (val === null || val === undefined) {
      return (
        <span className="spi-cell spi-cell-missing" title="Data SPI tidak tersedia">
          — / Tidak tersedia
        </span>
      );
    }

    const num = Number(val);
    let classSuffix = 'spi-normal';
    let label = 'Kondisi Normal';

    if (num <= -2.00) {
      classSuffix = 'spi-extreme-dry';
      label = 'Sangat Kering (≤ -2.00)';
    } else if (num <= -1.50) {
      classSuffix = 'spi-severe-dry';
      label = 'Kering Berat (-1.99 s.d. -1.50)';
    } else if (num <= -1.00) {
      classSuffix = 'spi-moderate-dry';
      label = 'Agak Kering (-1.49 s.d. -1.00)';
    } else if (num >= 2.00) {
      classSuffix = 'spi-extreme-wet';
      label = 'Sangat Basah (≥ +2.00)';
    } else if (num >= 1.50) {
      classSuffix = 'spi-severe-wet';
      label = 'Basah Berat (+1.50 s.d. +1.99)';
    } else if (num >= 1.00) {
      classSuffix = 'spi-moderate-wet';
      label = 'Agak Basah (+1.00 s.d. +1.49)';
    }

    return (
      <span className={`spi-cell ${classSuffix}`} title={`${label}: ${num.toFixed(2)}`}>
        {num >= 0 ? `+${num.toFixed(2)}` : num.toFixed(2)}
      </span>
    );
  };

  return (
    <div className="spi-data-table-container">
      {/* 1. Header & Primary Mode Switches */}
      <div className="spi-top-header">
        <div className="spi-header-left">
          <div className="spi-badge-pill">
            <Activity size={15} />
            <span>Standardized Precipitation Index</span>
          </div>
          <h2 className="spi-section-title">
            {sourceMode === 'FORECAST' ? 'Prediksi SPI (ECMWF)' : 'Data SPI'} — {periodType === 'DASARIAN' ? 'Resolusi Dasarian' : periodType === 'DAILY' ? 'Resolusi Harian' : 'Resolusi Bulanan'}{' '}
            {periodType === 'BULANAN'
              ? (timescale === '3M' || timescale === '90D' ? '(Akumulasi 90 Hari / 90d)' : '(Akumulasi 30 Hari / 30d)')
              : `(${timescale === '30D' ? 'Akumulasi 30 Hari / 30d' : 'Akumulasi 90 Hari / 90d'})`}
          </h2>
          <p className="spi-section-desc">
            {sourceMode === 'FORECAST' ? (
              <>
                Hasil prediksi indeks kekeringan SPI berbasis sambungan observasi &amp; prakiraan ECMWF (57 stasiun Kepri).
                {(meta?.selected_vintage || meta?.provenance?.forecast_vintage_date) && (
                  <span className="spi-prediksi-pill ml-2">
                    Vintage ECMWF: {meta.selected_vintage || meta.provenance.forecast_vintage_date}
                  </span>
                )}
              </>
            ) : (
              <>
                {periodType === 'DASARIAN' && (
                  <>Indeks kekeringan 57 stasiun Kepri &bull; Acuan PDKM: <strong>SPI Dasarian 90d</strong>.</>
                )}
                {periodType === 'DAILY' && (
                  <>Indeks kekeringan harian akumulasi 30 hari &amp; 90 hari (57 stasiun).</>
                )}
                {periodType === 'BULANAN' && (
                  <>Indeks kekeringan bulanan klimatologis Kepulauan Riau (57 stasiun).</>
                )}
              </>
            )}
          </p>
        </div>

        <div className="spi-header-actions flex items-center flex-wrap gap-2 mt-2 sm:mt-0">
          {onOpenGenerator && (
            <button
              type="button"
              className="btn-spi-generator-cta inline-flex items-center space-x-1.5 px-3 py-1.5 bg-[#1e3a5f] hover:bg-[#162d4a] text-white text-xs font-semibold rounded-md transition-colors"
              onClick={() => onOpenGenerator(periodType, timescale)}
              title="Hitung nilai SPI observasi maupun Prediksi SPI (ECMWF) dari data curah hujan harian"
            >
              <Cpu size={14} />
              <span>Generator SPI</span>
            </button>
          )}
          {onOpenManagement && (
            <button
              type="button"
              className="btn-spi-manage-secondary inline-flex items-center space-x-1.5 px-3 py-1.5 bg-white hover:bg-slate-50 text-slate-800 text-xs font-semibold rounded-md border border-slate-300 transition-colors"
              onClick={() => onOpenManagement('CORRECTIONS', 'SPI')}
              title="Buka panel Kelola Data SPI (Pembatalan Data)"
            >
              <Edit3 size={13} />
              <span>Kelola Data SPI</span>
            </button>
          )}
        </div>
      </div>

      {/* 2. Switch Controls Bar: Data Source, Resolution & Timescale */}
      <div className="spi-controls-card">
        <div className="spi-switch-group">
          <div className="switch-item">
            <span className="switch-label">Sumber Data:</span>
            <div className="segmented-switch" role="group" aria-label="Sumber Data SPI">
              <button
                type="button"
                className={`switch-btn ${sourceMode === 'OBS' ? 'active' : ''}`}
                onClick={() => handleSwitchSourceMode('OBS')}
              >
                Analisis (Observasi)
              </button>
              <button
                type="button"
                className={`switch-btn ${sourceMode === 'FORECAST' ? 'active' : ''}`}
                onClick={() => handleSwitchSourceMode('FORECAST')}
              >
                Prediksi SPI (ECMWF)
              </button>
            </div>
          </div>

          <div className="switch-item">
            <span className="switch-label">Resolusi Waktu:</span>
            <div className="segmented-switch" role="group" aria-label="Resolusi SPI">
              <button
                type="button"
                className={`switch-btn ${periodType === 'DAILY' ? 'active' : ''}`}
                disabled={sourceMode === 'FORECAST'}
                title={
                  sourceMode === 'FORECAST'
                    ? 'Prediksi SPI (ECMWF) tersedia pada resolusi Dasarian dan Bulanan'
                    : 'Tampilkan SPI Harian'
                }
                onClick={() => handleSwitchPeriodType('DAILY')}
              >
                SPI Harian
              </button>
              <button
                type="button"
                className={`switch-btn ${periodType === 'DASARIAN' ? 'active' : ''}`}
                onClick={() => handleSwitchPeriodType('DASARIAN')}
              >
                SPI Dasarian
              </button>
              <button
                type="button"
                className={`switch-btn ${periodType === 'BULANAN' ? 'active' : ''}`}
                onClick={() => handleSwitchPeriodType('BULANAN')}
              >
                SPI Bulanan
              </button>
            </div>
          </div>

          <div className="switch-item">
            <span className="switch-label">Periode Akumulasi:</span>
            {periodType === 'BULANAN' ? (
              <div className="segmented-switch" role="group" aria-label="Timescale SPI Bulanan">
                <button
                  type="button"
                  className={`switch-btn ${timescale !== '3M' && timescale !== '90D' ? 'active' : ''}`}
                  onClick={() => handleSwitchTimescale('1M')}
                >
                  30 Hari (30d)
                </button>
                <button
                  type="button"
                  className={`switch-btn ${timescale === '3M' || timescale === '90D' ? 'active' : ''}`}
                  onClick={() => handleSwitchTimescale('3M')}
                >
                  90 Hari (90d)
                </button>
              </div>
            ) : (
              <div className="segmented-switch" role="group" aria-label="Timescale SPI">
                <button
                  type="button"
                  className={`switch-btn ${timescale === '30D' ? 'active' : ''}`}
                  onClick={() => handleSwitchTimescale('30D')}
                >
                  30 Hari (30d)
                </button>
                <button
                  type="button"
                  className={`switch-btn ${timescale === '90D' ? 'active' : ''}`}
                  onClick={() => handleSwitchTimescale('90D')}
                >
                  90 Hari (90d)
                </button>
              </div>
            )}
          </div>

          {sourceMode === 'FORECAST' && (meta?.available_vintages?.length || 0) > 0 && (
            <div className="switch-item">
              <span className="switch-label">Vintage ECMWF:</span>
              <select
                className="spi-filter-select font-mono"
                value={selectedVintage || meta?.selected_vintage || ''}
                onChange={(e) => {
                  setSelectedVintage(e.target.value);
                  setPage(1);
                }}
                aria-label="Pilih Vintage Prakiraan ECMWF"
              >
                {meta.available_vintages.map((v) => (
                  <option key={v} value={v}>
                    {v}
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>

        {/* Filters Row */}
        <div className="spi-filters-row">
          <div className="filter-input-wrap">
            <label className="filter-tiny-label">Mulai Tanggal</label>
            <input
              type="date"
              className="spi-filter-date"
              value={startDate}
              onChange={(e) => { setStartDate(e.target.value); setPage(1); }}
            />
          </div>

          <div className="filter-input-wrap">
            <label className="filter-tiny-label">Sampai Tanggal</label>
            <input
              type="date"
              className="spi-filter-date"
              value={endDate}
              onChange={(e) => { setEndDate(e.target.value); setPage(1); }}
            />
          </div>

          <div className="filter-input-wrap search-stn-wrap">
            <label className="filter-tiny-label">Cari Stasiun Kolom</label>
            <div className="spi-search-inner">
              <Search size={13} className="spi-search-icon" />
              <input
                type="text"
                placeholder="Nama stasiun, ID, kabupaten..."
                className="spi-search-input"
                value={stationSearch}
                onChange={(e) => setStationSearch(e.target.value)}
              />
              {stationSearch && (
                <button
                  type="button"
                  className="spi-clear-btn"
                  onClick={() => setStationSearch('')}
                >
                  &times;
                </button>
              )}
            </div>
          </div>

          <div className="filter-input-wrap">
            <label className="filter-tiny-label">Urutan</label>
            <select
              className="spi-filter-select"
              value={order}
              onChange={(e) => { setOrder(e.target.value); setPage(1); }}
            >
              <option value="desc">Tanggal Terbaru ke Terlama</option>
              <option value="asc">Tanggal Terlama ke Terbaru</option>
            </select>
          </div>

          <div className="filter-input-wrap flex-end">
            <button
              type="button"
              className="btn-reset-spi"
              onClick={handleResetFilters}
              title="Reset filter tanggal dan pencarian"
            >
              <RotateCcw size={13} />
              <span>Reset</span>
            </button>
          </div>
        </div>
      </div>

      {/* 3. Legend Bar */}
      <div className="spi-legend-bar">
        <span className="spi-legend-title">Klasifikasi Indeks SPI:</span>
        <div className="spi-legend-chips">
          <span className="spi-chip chip-ext-dry">&le; -2.00 (AWAS / Sangat Kering)</span>
          <span className="spi-chip chip-sev-dry">-1.99 s.d. -1.50 (SIAGA / Kering)</span>
          <span className="spi-chip chip-mod-dry">-1.49 s.d. -1.00 (WASPADA / Agak Kering)</span>
          <span className="spi-chip chip-norm">-0.99 s.d. +0.99 (Normal)</span>
          <span className="spi-chip chip-mod-wet">+1.00 s.d. +1.49 (Agak Basah)</span>
          <span className="spi-chip chip-sev-wet">&ge; +1.50 (Sangat Basah)</span>
          <span className="spi-chip chip-miss">— (Tidak tersedia)</span>
        </div>
      </div>

      {/* 4. Main Spreadsheet Table */}
      <div
        className="spi-table-wrapper table-scroll-container"
        tabIndex={0}
        role="region"
        aria-label="Tabel Data Indeks Kekeringan SPI"
      >
        {loading && (
          <div className="table-loading-overlay">
            <div className="spin spinner-lg"></div>
            <span>Memuat tabel SPI ({periodType} {timescale})...</span>
          </div>
        )}

        {error && (
          <div className="table-error-banner">
            <AlertCircle size={18} />
            <span>{error}</span>
          </div>
        )}

        {!loading && !error && (meta?.status === 'NOT_GENERATED' || (sourceMode === 'FORECAST' && rows.length === 0)) && (
          <div className="p-6 text-center bg-sky-50/70 border border-sky-200 rounded-lg my-2">
            <Activity size={24} className="mx-auto text-sky-600 mb-2" />
            <p className="text-sm font-semibold text-slate-800">
              {meta?.message ||
                (sourceMode === 'FORECAST'
                  ? 'Prediksi SPI (ECMWF) belum digenerate untuk filter ini. Silakan jalankan Generator SPI dengan opsi Gabungkan Prakiraan ECMWF.'
                  : 'Data SPI Bulanan belum digenerate. Silakan jalankan Generator SPI.')}
            </p>
            {onOpenGenerator && (
              <button
                type="button"
                className="mt-3 inline-flex items-center space-x-1.5 px-3.5 py-1.5 bg-[#1e3a5f] hover:bg-[#162d4a] text-white text-xs font-semibold rounded-md transition-colors"
                onClick={() => onOpenGenerator(periodType, timescale)}
              >
                <Cpu size={14} />
                <span>Buka Generator SPI</span>
              </button>
            )}
          </div>
        )}

        {!loading && !error && meta?.status !== 'NOT_GENERATED' && !(sourceMode === 'FORECAST' && rows.length === 0) && (
          <table className="spi-spreadsheet-table">
            <thead>
              <tr>
                <th className="th-sticky-date">Tanggal / Periode</th>
                {visibleColumns.map((col) => (
                  <th key={col.station_id} className="th-station-col" title={`${col.station_name} (${col.kabupaten})`}>
                    <div className="th-stn-inner">
                      <span className="th-stn-name">{col.station_name}</span>
                      <span className="th-stn-id font-mono">{col.station_id}</span>

                    </div>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.length === 0 ? (
                <tr>
                  <td colSpan={visibleColumns.length + 1} className="td-empty-table">
                    Tidak ada catatan SPI yang memenuhi kriteria filter.
                  </td>
                </tr>
              ) : (
                rows.map((row, rIdx) => (
                  <tr key={rIdx} className={row.data_source_type === 'PREDIKSI' ? 'spi-row-prediksi' : ''}>
                    <td className="td-sticky-date font-mono font-medium">
                      <div className="spi-date-cell-wrap">
                        <span>{formatPeriodDate(row.date, periodType, row.period_label)}</span>
                        {row.data_source_type === 'PREDIKSI' && (
                          <span
                            className="spi-prediksi-pill"
                            title={`SPI berbasis Observasi + Prakiraan EnsMean ECMWF (Vintage ${row.forecast_vintage || '-'})`}
                          >
                            Prediksi (Obs+ECMWF)
                          </span>
                        )}
                      </div>
                    </td>
                    {visibleColumns.map((col) => {
                      const val = row.stations ? row.stations[col.station_id] : null;
                      return (
                        <td key={col.station_id} className="text-center font-mono font-medium">
                          {renderSpiCell(val, col.is_arg)}
                        </td>
                      );
                    })}
                  </tr>
                ))
              )}
            </tbody>
          </table>
        )}
      </div>

      {/* 5. Pagination Bar */}
      {meta && (
        <div className="table-pagination-bar">
          <div className="pagination-info">
            Menampilkan halaman <strong>{meta.page}</strong> dari <strong>{meta.total_pages}</strong> ({meta.total_records.toLocaleString('id-ID')} catatan total)
          </div>

          <div className="pagination-buttons">
            <button
              type="button"
              className="btn-page"
              onClick={() => setPage(1)}
              disabled={meta.page <= 1}
              title="Halaman Pertama"
            >
              <ChevronsLeft size={15} />
            </button>
            <button
              type="button"
              className="btn-page"
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              disabled={meta.page <= 1}
              title="Halaman Sebelumnya"
            >
              <ChevronLeft size={15} />
            </button>

            <span className="page-indicator font-mono">
              {meta.page} / {meta.total_pages}
            </span>

            <button
              type="button"
              className="btn-page"
              onClick={() => setPage((p) => Math.min(meta.total_pages, p + 1))}
              disabled={meta.page >= meta.total_pages}
              title="Halaman Berikutnya"
            >
              <ChevronRight size={15} />
            </button>
            <button
              type="button"
              className="btn-page"
              onClick={() => setPage(meta.total_pages)}
              disabled={meta.page >= meta.total_pages}
              title="Halaman Terakhir"
            >
              <ChevronsRight size={15} />
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
