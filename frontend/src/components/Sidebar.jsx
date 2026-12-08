import React, { useEffect } from 'react';
import { ShieldAlert, Database, BookOpen } from 'lucide-react';

// Extensible navigation registry — add future DSS-PIK pages in 1 line
export const NAV_ITEMS = [
  {
    id: 'dashboard',
    label: 'Peringatan Dini',
    subtitle: 'Peta bahaya, evaluasi & generator output',
    icon: ShieldAlert,
  },
  {
    id: 'data',
    label: 'Data Center',
    subtitle: 'Curah hujan, SPI & prakiraan ECMWF',
    icon: Database,
  },
  {
    id: 'kamus',
    label: 'Kamus',
    subtitle: 'Daftar istilah, ambang batas & panduan',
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
        className="nav-popover-backdrop"
        onClick={onClose}
        aria-hidden="true"
      />

      <aside
        className="nav-floating-popover"
        role="menu"
        aria-label="Navigasi Utama DSS-PIK"
      >
        <div className="nav-popover-header">
          <span className="nav-popover-kicker">NAVIGASI DSS-PIK</span>
        </div>

        <nav className="nav-popover-list" role="tablist" aria-orientation="vertical">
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
                className={`nav-popover-item ${isActive ? 'active' : ''}`}
                onClick={() => handleSelect(item.id)}
              >
                <span className="nav-popover-icon-wrap">
                  <IconComp size={16} className="nav-popover-icon" />
                </span>
                <span className="nav-popover-text">
                  <span className="nav-popover-title">{item.label}</span>
                  <span className="nav-popover-subtitle">{item.subtitle}</span>
                </span>
              </button>
            );
          })}
        </nav>

        <div className="nav-popover-footer">
          <span>DSS-PIK &bull; Stamet RHF Tanjungpinang</span>
        </div>
      </aside>
    </>
  );
}
