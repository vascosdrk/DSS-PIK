import React from 'react';
import { ShieldAlert, Database, ClipboardCheck, NotebookPen, BookOpen } from 'lucide-react';

// Extensible navigation registry — add future DSS-PIK pages in 1 line
export const NAV_ITEMS = [
  {
    id: 'dashboard',
    label: 'Peringatan Dini',
    shortLabel: 'Pantau',
    icon: ShieldAlert,
  },
  {
    id: 'data',
    label: 'Pusat Data',
    shortLabel: 'Data',
    icon: Database,
  },
  {
    id: 'sop',
    label: 'Operasional',
    shortLabel: 'Operasional',
    icon: ClipboardCheck,
  },
  {
    id: 'logbook',
    label: 'Logbook Operasional',
    shortLabel: 'Logbook',
    icon: NotebookPen,
  },
  {
    id: 'kamus',
    label: 'Kamus',
    shortLabel: 'Kamus',
    icon: BookOpen,
  },
];

export default function Sidebar({
  isOpen = true,
  onClose,
  activeTab = 'dashboard',
  onSelectTab,
}) {
  const handleSelect = (itemId) => {
    if (onSelectTab) onSelectTab(itemId);
    // Keep persistent on desktop (>= 900px); collapse on narrow mobile viewports after selection
    if (onClose && typeof window !== 'undefined' && window.innerWidth < 900) {
      onClose();
    }
  };

  return (
    <aside
      className={`sidebar-icon-rail ds-lens ${isOpen ? 'open' : 'closed'}`}
      aria-label="Navigasi Utama DSS-PIK"
      aria-hidden={!isOpen}
    >
      <div className="sidebar-rail-inner">
        <nav className="sidebar-rail-nav" role="navigation" aria-label="Menu Utama">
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
                aria-label={item.label}
                aria-current={isActive ? 'page' : undefined}
                title={item.label}
                data-tooltip={item.label}
                className={`sidebar-rail-btn sidebar-rail-item ${isActive ? 'active' : ''}`}
                onClick={() => handleSelect(item.id)}
              >
                <IconComp size={19} className="sidebar-rail-icon" />
                <span className="sidebar-rail-label">{item.shortLabel}</span>
              </button>
            );
          })}
        </nav>
      </div>
    </aside>
  );
}
