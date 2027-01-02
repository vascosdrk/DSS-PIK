/**
 * Shared Asia/Jakarta (WIB) calendar helpers for dynamic year & date filters.
 * Ensures current WIB year (2027 and every future year automatically) is always
 * immediately selectable across Pusat Data, Operasional, Period Selector, and Logbook.
 */

export function getCurrentDatePartsWib() {
  try {
    const fmt = new Intl.DateTimeFormat('en-CA', {
      timeZone: 'Asia/Jakarta',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    });
    const parts = fmt.formatToParts(new Date());
    const map = {};
    parts.forEach((p) => {
      map[p.type] = p.value;
    });
    const year = Number(map.year) || new Date().getFullYear();
    const month = Number(map.month) || new Date().getMonth() + 1;
    const day = Number(map.day) || new Date().getDate();
    return {
      year,
      month,
      day,
      iso: `${String(year).padStart(4, '0')}-${String(month).padStart(2, '0')}-${String(day).padStart(2, '0')}`,
    };
  } catch {
    const now = new Date();
    const year = now.getFullYear();
    const month = now.getMonth() + 1;
    const day = now.getDate();
    return {
      year,
      month,
      day,
      iso: `${String(year).padStart(4, '0')}-${String(month).padStart(2, '0')}-${String(day).padStart(2, '0')}`,
    };
  }
}

export function getCurrentYearWib() {
  return getCurrentDatePartsWib().year;
}

/**
 * Returns deduplicated descending integer years covering
 * [minYear .. max(currentYearWib + futurePadding, ...extraYears)].
 */
export function buildDescendingYears({
  minYear = 1981,
  extraYears = [],
  futurePadding = 0,
} = {}) {
  const curYear = getCurrentYearWib();
  const numericExtras = (extraYears || [])
    .map((y) => Number(y))
    .filter((y) => Number.isInteger(y) && y >= 1900 && y <= 2200);
  const maxYear = Math.max(curYear + futurePadding, ...numericExtras);
  const floorYear = Math.min(minYear, ...numericExtras);
  const out = [];
  for (let y = maxYear; y >= floorYear; y -= 1) {
    out.push(y);
  }
  return out;
}
