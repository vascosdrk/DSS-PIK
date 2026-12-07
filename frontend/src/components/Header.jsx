import React, { useState, useEffect, useRef } from 'react';
import { RefreshCw, Activity, MapPin, ShieldAlert, Database, BookOpen, User, LogOut, Clock } from 'lucide-react';
import { API_ENDPOINTS, authFetch } from '../config';

function formatClockParts(epochMs) {
  const pad2 = (n) => String(n).padStart(2, '0');
  const utc = new Date(epochMs);
  const wib = new Date(epochMs + 7 * 3600 * 1000);
  return {
    wib: `${pad2(wib.getUTCHours())}:${pad2(wib.getUTCMinutes())}:${pad2(wib.getUTCSeconds())} WIB`,
    utc: `${pad2(utc.getUTCHours())}:${pad2(utc.getUTCMinutes())}:${pad2(utc.getUTCSeconds())} UTC`,
  };
}

export default function Header({
  onRefresh,
  loading,
  totalStations,
  lastUpdated,
  activeTab = 'dashboard',
  onSelectTab,
  currentUser,
  onLogout,
}) {
  const offsetMsRef = useRef(0);
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [timeSource, setTimeSource] = useState('server_fallback');

  useEffect(() => {
    let isMounted = true;

    const syncClock = async () => {
      try {
        const t0 = Date.now();
        const res = await authFetch(API_ENDPOINTS.SYSTEM_TIME);
        const t1 = Date.now();
        if (!res.ok) return;
        const data = await res.json();
        if (!isMounted || typeof data?.epoch_ms !== 'number') return;
        const halfRtt = Math.round((t1 - t0) / 2);
        offsetMsRef.current = (data.epoch_ms + halfRtt) - t1;
        setTimeSource(data.source || 'server_fallback');
        setNowMs(Date.now() + offsetMsRef.current);
      } catch {
        // Offline / transient network issue: keep ticking smoothly with local offset
      }
    };

    syncClock();
    const tickId = setInterval(() => {
      setNowMs(Date.now() + offsetMsRef.current);
    }, 1000);
    const resyncId = setInterval(syncClock, 5 * 60 * 1000);

    return () => {
      isMounted = false;
      clearInterval(tickId);
      clearInterval(resyncId);
    };
  }, []);

  const liveClock = formatClockParts(nowMs);
  const clockTooltip =
    timeSource === 'ntp.bmkg.go.id'
      ? 'Sumber: ntp.bmkg.go.id (sinkronisasi otomatis tiap 5 menit)'
      : 'Sumber: jam server lokal (fallback offline ntp.bmkg.go.id)';

  const formatTime = (isoStr) => {
    if (!isoStr) return '-';
    try {
      const d = new Date(isoStr);
      return d.toLocaleString('id-ID', {
        day: '2-digit',
        month: 'short',
        year: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        timeZoneName: 'short',
      });
    } catch {
      return isoStr;
    }
  };

  return (
    <header className="header-container">
      <div className="header-left">
        <div className="header-brand-block">
          <div className="header-wordmark-container">
            <img
              src="/dss_pik_shield_white_line_transparent.png"
              alt="Logo DSS-PIK"
              className="bmkg-header-logo"
            />
            <div>
              <div className="header-title-row">
                <span className="header-brand-title">
                  <em>Decision Support System</em> - Peringatan Iklim Kepri
                </span>
              </div>
              <p className="header-subtitle">
                Stasiun Meteorologi Kelas II Raja Haji Fisabilillah Tanjungpinang
              </p>
            </div>
          </div>
        </div>

        {/* Primary Navigation Menu */}
        <nav className="header-nav-tabs" role="tablist">
          <button
            className={`header-nav-tab ${activeTab === 'dashboard' ? 'active' : ''}`}
            onClick={() => onSelectTab && onSelectTab('dashboard')}
            role="tab"
            aria-selected={activeTab === 'dashboard'}
          >
            <ShieldAlert size={15} />
            <span>Peringatan Dini</span>
          </button>
          <button
            className={`header-nav-tab ${activeTab === 'data' || activeTab === 'rainfall-table' ? 'active' : ''}`}
            onClick={() => onSelectTab && onSelectTab('data')}
            role="tab"
            aria-selected={activeTab === 'data' || activeTab === 'rainfall-table'}
          >
            <Database size={15} />
            <span>Data Center</span>
          </button>
          <button
            className={`header-nav-tab ${activeTab === 'kamus' ? 'active' : ''}`}
            onClick={() => onSelectTab && onSelectTab('kamus')}
            role="tab"
            aria-selected={activeTab === 'kamus'}
          >
            <BookOpen size={15} />
            <span>Kamus</span>
          </button>
        </nav>
      </div>

      <div className="header-right">
        <div className="header-meta-item" title={clockTooltip}>
          <span className="meta-label">Waktu Standar BMKG</span>
          <span className="meta-value font-mono" style={{ fontVariantNumeric: 'tabular-nums' }}>
            <Clock size={13} className="meta-icon" /> {liveClock.wib} <span style={{ opacity: 0.6, margin: '0 2px' }}>|</span> {liveClock.utc}
          </span>
        </div>

        <div className="header-meta-item">
          <span className="meta-label">Cakupan Wilayah</span>
          <span className="meta-value font-mono">
            <MapPin size={13} className="meta-icon" /> Kepulauan Riau ({totalStations || 57} Titik)
          </span>
        </div>

        <div className="header-meta-item">
          <span className="meta-label">Pembaruan Sistem</span>
          <span className="meta-value font-mono">
            <Activity size={13} className="meta-icon" /> {formatTime(lastUpdated)}
          </span>
        </div>

        {currentUser && (
          <div className="operator-badge-pill" title="Operator yang sedang bertugas">
            <User size={13} />
            <span className="font-mono">{currentUser.username || 'klimatkepri'}</span>
          </div>
        )}

        <button
          className="btn-refresh"
          onClick={onRefresh}
          disabled={loading}
          title="Segarkan dan evaluasi ulang seluruh data operasional (CH, SPI, Probabilitas) serta Decision Engine"
        >
          <RefreshCw size={14} className={loading ? 'spin' : ''} />
          <span>{loading ? 'Mengevaluasi…' : 'Segarkan & Evaluasi'}</span>
        </button>

        {onLogout && (
          <button
            className="btn-logout"
            onClick={onLogout}
            title="Keluar dari sistem DSS-PIK"
          >
            <LogOut size={13} />
            <span>Keluar</span>
          </button>
        )}
      </div>
    </header>
  );
}
