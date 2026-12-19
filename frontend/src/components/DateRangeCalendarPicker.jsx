import React, { useState, useEffect, useMemo, useRef } from 'react';
import { Calendar as CalendarIcon, ChevronLeft, ChevronRight, RotateCcw } from 'lucide-react';

const MONTH_NAMES_ID = [
  'Januari', 'Februari', 'Maret', 'April', 'Mei', 'Juni',
  'Juli', 'Agustus', 'September', 'Oktober', 'November', 'Desember',
];

const WEEKDAYS_ID = ['Min', 'Sen', 'Sel', 'Rab', 'Kam', 'Jum', 'Sab'];

function toIsoDate(year, monthIndex, day) {
  return `${year}-${String(monthIndex + 1).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
}

function parseIsoParts(iso) {
  const m = String(iso || '').match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!m) {
    const now = new Date();
    return { year: now.getFullYear(), monthIndex: now.getMonth(), day: now.getDate() };
  }
  return { year: Number(m[1]), monthIndex: Number(m[2]) - 1, day: Number(m[3]) };
}

export function countDaysInclusive(startIso, endIso) {
  if (!startIso) return 0;
  const effEnd = endIso || startIso;
  const d0 = new Date(`${startIso}T00:00:00`);
  const d1 = new Date(`${effEnd}T00:00:00`);
  if (Number.isNaN(d0.getTime()) || Number.isNaN(d1.getTime())) return 0;
  const diff = Math.round((d1.getTime() - d0.getTime()) / 86400000);
  return diff >= 0 ? diff + 1 : 0;
}

export function expandIsoDateRange(startIso, endIso, maxDays = 31) {
  if (!startIso) return [];
  const effEnd = endIso || startIso;
  const d0 = new Date(`${startIso}T00:00:00`);
  const d1 = new Date(`${effEnd}T00:00:00`);
  if (Number.isNaN(d0.getTime()) || Number.isNaN(d1.getTime()) || d1 < d0) return [startIso];
  const out = [];
  const cur = new Date(d0.getTime());
  while (cur <= d1 && out.length < maxDays) {
    out.push(toIsoDate(cur.getFullYear(), cur.getMonth(), cur.getDate()));
    cur.setDate(cur.getDate() + 1);
  }
  return out;
}

export default function DateRangeCalendarPicker({
  startDate,
  endDate,
  onChange,
  maxDays = 31,
  label = 'Tanggal Hujan',
}) {
  const effectiveStart = startDate || toIsoDate(new Date().getFullYear(), new Date().getMonth(), new Date().getDate());
  const effectiveEnd = endDate || effectiveStart;

  const [isOpen, setIsOpen] = useState(false);
  // pickStage: 'IDLE' (clicking picks a new single date) | 'PICKING_END' (1st click done, 2nd click sets range end)
  const [pickStage, setPickStage] = useState('IDLE');
  const [hoverDate, setHoverDate] = useState('');
  const [rangeWarn, setRangeWarn] = useState('');

  const initParts = parseIsoParts(effectiveStart);
  const [viewYear, setViewYear] = useState(initParts.year);
  const [viewMonth, setViewMonth] = useState(initParts.monthIndex);

  const wrapperRef = useRef(null);

  // Sync displayed calendar month when external startDate changes (e.g. Extreme Alert preset)
  useEffect(() => {
    const p = parseIsoParts(effectiveStart);
    setViewYear(p.year);
    setViewMonth(p.monthIndex);
  }, [effectiveStart]);

  // Close popover on outside click or Escape key
  useEffect(() => {
    if (!isOpen) return undefined;
    const handlePointerDown = (e) => {
      if (wrapperRef.current && !wrapperRef.current.contains(e.target)) {
        setIsOpen(false);
        setPickStage('IDLE');
        setHoverDate('');
      }
    };
    const handleKeyDown = (e) => {
      if (e.key === 'Escape') {
        setIsOpen(false);
        setPickStage('IDLE');
        setHoverDate('');
      }
    };
    document.addEventListener('mousedown', handlePointerDown);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handlePointerDown);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [isOpen]);

  const calendarCells = useMemo(() => {
    const firstWeekday = new Date(viewYear, viewMonth, 1).getDay();
    const daysInMonth = new Date(viewYear, viewMonth + 1, 0).getDate();
    const cells = [];
    for (let i = 0; i < firstWeekday; i += 1) {
      cells.push({ key: `pad-${i}`, iso: null, day: null });
    }
    for (let d = 1; d <= daysInMonth; d += 1) {
      const iso = toIsoDate(viewYear, viewMonth, d);
      cells.push({ key: iso, iso, day: d });
    }
    return cells;
  }, [viewYear, viewMonth]);

  const dayCount = countDaysInclusive(effectiveStart, effectiveEnd);
  const isRange = effectiveStart !== effectiveEnd && dayCount > 1;

  const displayText = isRange
    ? `${effectiveStart} s.d. ${effectiveEnd}`
    : effectiveStart;

  const goPrevMonth = () => {
    setRangeWarn('');
    if (viewMonth === 0) {
      setViewYear((y) => y - 1);
      setViewMonth(11);
    } else {
      setViewMonth((m) => m - 1);
    }
  };

  const goNextMonth = () => {
    setRangeWarn('');
    if (viewMonth === 11) {
      setViewYear((y) => y + 1);
      setViewMonth(0);
    } else {
      setViewMonth((m) => m + 1);
    }
  };

  const handleDayClick = (clickedIso) => {
    setRangeWarn('');
    if (pickStage === 'IDLE') {
      // 1st click: immediately select single date (usable as single-day right away!)
      onChange(clickedIso, clickedIso);
      setPickStage('PICKING_END');
      setHoverDate('');
      return;
    }

    // 2nd click: block contiguous range [start..end]
    if (clickedIso === effectiveStart) {
      onChange(clickedIso, clickedIso);
      setPickStage('IDLE');
      setHoverDate('');
      return;
    }

    const [s, e] = clickedIso < effectiveStart
      ? [clickedIso, effectiveStart]
      : [effectiveStart, clickedIso];

    const span = countDaysInclusive(s, e);
    if (span > maxDays) {
      setRangeWarn(`Rentang melebihi batas maksimal ${maxDays} hari (${span} hari dipilih). Pilih rentang ≤ ${maxDays} hari.`);
      return;
    }

    onChange(s, e);
    setPickStage('IDLE');
    setHoverDate('');
  };

  const previewRange = useMemo(() => {
    if (pickStage === 'PICKING_END' && hoverDate && hoverDate !== effectiveStart) {
      const [s, e] = hoverDate < effectiveStart ? [hoverDate, effectiveStart] : [effectiveStart, hoverDate];
      if (countDaysInclusive(s, e) <= maxDays) {
        return { start: s, end: e, isPreview: true };
      }
    }
    return { start: effectiveStart, end: effectiveEnd, isPreview: false };
  }, [pickStage, hoverDate, effectiveStart, effectiveEnd, maxDays]);

  return (
    <div className="drcp-wrap" ref={wrapperRef}>
      <span className="drcp-label">{label}:</span>
      <button
        type="button"
        className={`drcp-trigger ${isOpen ? 'open' : ''}`}
        onClick={() => {
          setIsOpen((prev) => !prev);
          setRangeWarn('');
        }}
        aria-expanded={isOpen}
        aria-haspopup="dialog"
      >
        <CalendarIcon size={14} className="drcp-trigger-icon" />
        <span className="drcp-trigger-text font-mono">{displayText}</span>
        <span className={`drcp-count-badge ${isRange ? 'range' : ''}`}>
          {dayCount} hari
        </span>
      </button>

      {isOpen && (
        <div className="drcp-popover" role="dialog" aria-label="Pilih Tanggal atau Rentang Harian">
          <div className="drcp-header">
            <button
              type="button"
              className="drcp-nav-btn"
              onClick={goPrevMonth}
              aria-label="Bulan sebelumnya"
            >
              <ChevronLeft size={15} />
            </button>
            <div className="drcp-month-title">
              {MONTH_NAMES_ID[viewMonth]} {viewYear}
            </div>
            <button
              type="button"
              className="drcp-nav-btn"
              onClick={goNextMonth}
              aria-label="Bulan berikutnya"
            >
              <ChevronRight size={15} />
            </button>
          </div>

          <div className="drcp-weekdays">
            {WEEKDAYS_ID.map((w) => (
              <div key={w} className="drcp-weekday">{w}</div>
            ))}
          </div>

          <div className="drcp-grid" onMouseLeave={() => setHoverDate('')}>
            {calendarCells.map((cell) => {
              if (!cell.iso) {
                return <div key={cell.key} className="drcp-day-empty" />;
              }
              const isStart = cell.iso === previewRange.start;
              const isEnd = cell.iso === previewRange.end;
              const isSingle = isStart && isEnd;
              const isMid = cell.iso > previewRange.start && cell.iso < previewRange.end;

              const cls = [
                'drcp-day',
                isSingle ? 'is-single' : '',
                !isSingle && isStart ? 'is-start' : '',
                !isSingle && isEnd ? 'is-end' : '',
                isMid ? 'is-in-range' : '',
                previewRange.isPreview && (isEnd || isMid) ? 'is-preview' : '',
              ]
                .filter(Boolean)
                .join(' ');

              return (
                <button
                  key={cell.key}
                  type="button"
                  className={cls}
                  onClick={() => handleDayClick(cell.iso)}
                  onMouseEnter={() => {
                    if (pickStage === 'PICKING_END') setHoverDate(cell.iso);
                  }}
                >
                  {cell.day}
                </button>
              );
            })}
          </div>

          {rangeWarn && <div className="drcp-warn">{rangeWarn}</div>}

          <div className="drcp-footer">
            <div className="drcp-hint">
              Klik 1 tanggal untuk harian tunggal, atau klik tanggal akhir untuk memblok rentang — maks. {maxDays} hari.
            </div>
            <div className="drcp-footer-actions">
              {isRange && (
                <button
                  type="button"
                  className="drcp-reset-btn"
                  onClick={() => {
                    onChange(effectiveStart, effectiveStart);
                    setPickStage('IDLE');
                    setRangeWarn('');
                  }}
                >
                  <RotateCcw size={12} />
                  <span>Reset 1 Hari</span>
                </button>
              )}
              <button
                type="button"
                className="drcp-done-btn"
                onClick={() => {
                  setIsOpen(false);
                  setPickStage('IDLE');
                }}
              >
                Terapkan
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
