import React, { useEffect } from 'react';
import { ClipboardEdit, X } from 'lucide-react';
import KartuHujanForm from './KartuHujanForm';

export default function KartuHujanModal({
  isOpen,
  onClose,
  onSaved,
  onOpenExtremeMap,
}) {
  useEffect(() => {
    if (!isOpen) return undefined;
    const handleKey = (e) => {
      if (e.key === 'Escape' && onClose) {
        onClose();
      }
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  return (
    <div
      className="kh-modal-overlay"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget && onClose) {
          onClose();
        }
      }}
    >
      <div
        className="kh-modal-shell"
        role="dialog"
        aria-modal="true"
        aria-labelledby="kh-modal-title"
      >
        <div className="kh-modal-header">
          <div className="kh-modal-title-group">
            <div className="kh-modal-icon">
              <ClipboardEdit size={18} />
            </div>
            <div>
              <h3 id="kh-modal-title" className="kh-modal-title">
                Input Harian &mdash; Kartu Hujan Multi-Wilayah
              </h3>
              <p className="kh-modal-sub">
                Entri cepat curah hujan harian per wilayah sesuai urutan 57 pos kanonis DSS-PIK.
              </p>
            </div>
          </div>
          <button
            type="button"
            className="kh-modal-close-btn"
            onClick={onClose}
            aria-label="Tutup modal Kartu Hujan"
          >
            <X size={18} />
          </button>
        </div>

        <div className="kh-modal-body">
          <KartuHujanForm
            isModal
            onSaved={onSaved}
            onOpenExtremeMap={(targetDate) => {
              if (onClose) onClose();
              if (onOpenExtremeMap) onOpenExtremeMap(targetDate);
            }}
          />
        </div>
      </div>
    </div>
  );
}
