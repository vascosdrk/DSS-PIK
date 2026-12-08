import React from 'react';
import { ShieldAlert, Database, BookOpen, PanelLeftClose } from 'lucide-react';

// Extensible navigation registry — add future DSS-PIK pages in 1 line
export const NAV_ITEMS = [
  { id: 'dashboard', label: 'Peringatan Dini', icon: ShieldAlert },
  { id: 'data', label: 'Data Center', icon: Database },
  { id: 'kamus', label: 'Kamus', icon: BookOpen },
];

export default function Sidebar({
  isOpen = false,
  onClose,
  activeTab = 'dashboard',
  onSelectTab,
}) {
  const handleSelect = (itemId) => {
    if (onSelectTab) onSelectTab(itemId);
    if (typeof window !== 'undefined' && window.innerWidth < 1024 && onClose) {
      onClose();
    }
  };

  return (
    <>
      {/* Mobile / Narrow Viewport Backdrop */}
      {isOpen && (
        <div
          className="sidebar-mobile-backdrop"
          onClick={onClose}
          aria-hidden="true"
        />
      )}

      <aside
        className={`app-sidebar ${isOpen ? 'open' : 'collapsed'}`}
        aria-label="Navigasi Utama DSS-PIK"
        aria-hidden={!isOpen}
      >
        <div className="sidebar-inner">
          <div className="sidebar-header">
            <span className="sidebar-section-label">NAVIGASI</span>
            <button
              type="button"
              className="btn-sidebar-collapse"
              onClick={onClose}
              title="Sembunyikan sidebar navigasi"
              aria-label="Sembunyikan sidebar navigasi"
            >
              <PanelLeftClose size={16} />
            </button>
          </div>

          <nav className="sidebar-nav-list" role="tablist" aria-orientation="vertical">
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
                  role="tab"
                  aria-selected={isActive}
                  className={`sidebar-nav-item ${isActive ? 'active' : ''}`}
                  onClick={() => handleSelect(item.id)}
                >
                  <IconComp size={16} className="sidebar-nav-icon" />
                  <span className="sidebar-nav-label">{item.label}</span>
                </button>
              );
            })}
          </nav>

          <div className="sidebar-footer-meta">
            <span className="sidebar-footer-badge">DSS-PIK Kepri</span>
          </div>
        </div>
      </aside>
    </>
  );
}
