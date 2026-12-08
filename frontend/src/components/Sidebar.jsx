import React from 'react';
import { ShieldAlert, Database, BookOpen } from 'lucide-react';
import dssPikLogoHitam from '../assets/dss-pik-logo-hitam.png';

// Extensible navigation registry — add future DSS-PIK pages in 1 line
export const NAV_ITEMS = [
  {
    id: 'dashboard',
    label: 'Peringatan Dini',
    icon: ShieldAlert,
  },
  {
    id: 'data',
    label: 'Data Center',
    icon: Database,
  },
  {
    id: 'kamus',
    label: 'Kamus',
    icon: BookOpen,
  },
];

export default function Sidebar({
  isOpen = false,
  onClose,
  activeTab = 'dashboard',
  onSelectTab,
}) {
  const handleSelect = (itemId) => {
    if (onSelectTab) onSelectTab(itemId);
    // Persistent docked panel on desktop (>= 900px): stays open until DSS-PIK logo is clicked again.
    // On narrow mobile viewports (< 900px), collapse after navigation so workspace remains readable.
    if (onClose && typeof window !== 'undefined' && window.innerWidth < 900) {
      onClose();
    }
  };

  return (
    <aside
      className={`sidebar-docked ${isOpen ? 'open' : 'closed'}`}
      aria-label="Navigasi Utama DSS-PIK"
      aria-hidden={!isOpen}
    >
      <div className="sidebar-docked-inner">
        <div className="sidebar-brand-header">
          <img
            src={dssPikLogoHitam}
            alt="Logo DSS-PIK"
            className="sidebar-brand-logo"
          />
          <span className="sidebar-brand-title">DSS-PIK</span>
        </div>

        <nav className="sidebar-nav" role="navigation" aria-label="Menu Utama">
          <span className="sidebar-section-label">MENU UTAMA</span>
          <div className="sidebar-nav-list">
            {NAV_ITEMS.map((item) => {
              const IconComp = item.icon;
              const isActive =
                item.id === 'data'
                  ? activeTab === 'data' || activeTab === 'rainfall-table'
                  : activeTab === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  tabIndex={isOpen ? 0 : -1}
                  aria-current={isActive ? 'page' : undefined}
                  className={`sidebar-nav-item ${isActive ? 'active' : ''}`}
                  onClick={() => handleSelect(item.id)}
                >
                  <IconComp size={18} className="sidebar-nav-icon" />
                  <span className="sidebar-nav-label">{item.label}</span>
                </button>
              );
            })}
          </div>
        </nav>

        <div className="sidebar-footer">
          <span>BMKG Kepulauan Riau</span>
        </div>
      </div>
    </aside>
  );
}
