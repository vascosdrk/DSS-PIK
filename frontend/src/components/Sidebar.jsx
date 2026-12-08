import React, { useEffect } from 'react';
import { ShieldAlert, Database, BookOpen, X } from 'lucide-react';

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
  useEffect(() => {
    if (!isOpen) return;
    const handleKeyDown = (e) => {
      if (e.key === 'Escape' && onClose) {
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  const handleSelect = (itemId) => {
    if (onSelectTab) onSelectTab(itemId);
    if (onClose) onClose();
  };

  return (
    <>
      <div
        className="sidebar-overlay-backdrop"
        onClick={onClose}
        aria-hidden="true"
      />

      <aside
        className="sidebar-overlay-drawer"
        role="dialog"
        aria-modal="true"
        aria-label="Navigasi Utama DSS-PIK"
      >
        <div className="sidebar-drawer-header">
          <div className="sidebar-drawer-brand">
            <span className="sidebar-drawer-logo-badge">
              <img
                src="/dss_pik_shield_white_line_transparent.png"
                alt="Logo DSS-PIK"
                className="sidebar-drawer-logo"
              />
            </span>
            <div className="sidebar-drawer-brand-text">
              <span className="sidebar-drawer-brand-title">DSS-PIK</span>
              <span className="sidebar-drawer-brand-sub">Stamet RHF Tanjungpinang</span>
            </div>
          </div>
          <button
            type="button"
            className="sidebar-drawer-close"
            onClick={onClose}
            aria-label="Tutup menu navigasi"
            title="Tutup menu"
          >
            <X size={16} />
          </button>
        </div>

        <nav className="sidebar-drawer-nav" role="menu" aria-label="Menu Utama">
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
                role="menuitem"
                aria-current={isActive ? 'page' : undefined}
                className={`sidebar-drawer-item ${isActive ? 'active' : ''}`}
                onClick={() => handleSelect(item.id)}
              >
                <IconComp size={18} className="sidebar-drawer-item-icon" />
                <span className="sidebar-drawer-item-label">{item.label}</span>
              </button>
            );
          })}
        </nav>

        <div className="sidebar-drawer-footer">
          <span>BMKG Kepulauan Riau</span>
        </div>
      </aside>
    </>
  );
}
