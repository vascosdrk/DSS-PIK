import React, { useState, useEffect, useRef } from 'react';
import { RefreshCw, MapPin, User, LogOut, Clock, Moon, Sun } from 'lucide-react';
import { API_ENDPOINTS, authFetch } from '../config';
import { useTheme, THEME_LIGHT, THEME_NORDIC_SLATE } from '../utils/theme';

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
  sidebarOpen = false,
  onToggleSidebar,
  currentUser,
  onLogout,
}) {
  const offsetMsRef = useRef(0);
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [timeSource, setTimeSource] = useState('server_fallback');
  const { isNordicSlate, setTheme } = useTheme();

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

  return (
    <header className="header-container ds-lens">
      <div className="header-left">
        <div className="header-wordmark-container">
          <div className="header-logo-slot">
            <button
              type="button"
              className={`header-logo-trigger ${sidebarOpen ? 'open' : ''}`}
              onClick={onToggleSidebar}
              aria-expanded={sidebarOpen}
              aria-label={sidebarOpen ? 'Tutup menu navigasi' : 'Buka menu navigasi'}
              title={sidebarOpen ? 'Tutup Menu Navigasi' : 'Buka Menu Navigasi'}
            >
              <img
                src="/dss_pik_shield_white_line_transparent.png"
                alt="Logo DSS-PIK"
                className="bmkg-header-logo"
              />
            </button>
          </div>
          <div className="header-brand-text">
            <div className="header-title-row">
              <span className="header-brand-title">
                Decision Support System - Peringatan Iklim Kepri
              </span>
            </div>
            <p className="header-subtitle">
              Stasiun Meteorologi Kelas II Raja Haji Fisabilillah Tanjungpinang
            </p>
          </div>
        </div>
      </div>

      <div className="header-right">
        <div className="header-meta-item header-meta-compact" title={clockTooltip}>
          <span className="meta-value font-mono" style={{ fontVariantNumeric: 'tabular-nums' }}>
            <Clock size={13} className="meta-icon" /> {liveClock.wib} <span style={{ opacity: 0.6, margin: '0 2px' }}>|</span> {liveClock.utc}
          </span>
        </div>

        <div className="header-meta-item header-meta-compact">
          <span className="meta-value font-mono">
            <MapPin size={13} className="meta-icon" /> Kepulauan Riau
          </span>
        </div>

        {currentUser && (
          <div className="operator-badge-pill" title="Operator yang sedang bertugas">
            <User size={13} />
            <span className="font-mono">{currentUser.username || 'klimatkepri'}</span>
          </div>
        )}

        <div
          className="ds-theme-icon-switch"
          role="group"
          aria-label="Pilih tema tampilan"
        >
          <button
            type="button"
            className={`ds-theme-icon-btn ds-theme-sun ${!isNordicSlate ? 'active' : ''}`}
            onClick={() => setTheme(THEME_LIGHT)}
            aria-pressed={!isNordicSlate}
            aria-label="Mode Terang"
            title="Mode Terang"
          >
            <Sun size={15} />
          </button>
          <button
            type="button"
            className={`ds-theme-icon-btn ds-theme-moon ${isNordicSlate ? 'active' : ''}`}
            onClick={() => setTheme(THEME_NORDIC_SLATE)}
            aria-pressed={isNordicSlate}
            aria-label="Mode Gelap"
            title="Mode Gelap"
          >
            <Moon size={15} />
          </button>
        </div>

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
