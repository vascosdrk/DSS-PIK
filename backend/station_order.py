"""
backend/station_order.py

Single Source of Truth for the Canonical 57-Station Kepulauan Riau Ordering
(matching Timeseries_Kepri.xls sheet HARIAN / Data Curah Hujan Pusat Data):
  - Index 0..51 : 52 active manual rainfall stations starting from
                  21720201A (Stamet RHF Tanjungpinang), 21010701A (Bintan Utara),
                  ..., up to 3 Kabupaten Anambas stations (Stamet Tarempa, Langir, Bukit Padi / UPT Benih Pertanian).
  - Index 52..56: 5 active ARG stations at the end
                  (ARG Bintan Timur, ARG Tembeling, ARG Pulau Setokok, ARG Tanjung Balai Karimun, ARG Singkep).

Reads strictly from tracked `backend/assets/canonical_station_order.json` so it works
identically in local development and Coolify/Docker production containers (no `data/` dependency).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, TypeVar

T = TypeVar("T")

ASSETS_PATH = Path(__file__).resolve().parent / "assets" / "canonical_station_order.json"


def _load_canonical_entries() -> List[Dict[str, Any]]:
    data = json.loads(ASSETS_PATH.read_text(encoding="utf-8"))
    stations = data.get("stations") or []
    return sorted(stations, key=lambda x: int(x.get("rank", 9999)))


CANONICAL_STATION_ENTRIES: List[Dict[str, Any]] = _load_canonical_entries()
CANONICAL_STATION_ORDER: List[str] = [str(e["station_id"]) for e in CANONICAL_STATION_ENTRIES]
CANONICAL_STATION_MAP: Dict[str, Dict[str, Any]] = {
    str(e["station_id"]).upper(): e for e in CANONICAL_STATION_ENTRIES
}
CANONICAL_STATION_RANK: Dict[str, int] = {
    str(e["station_id"]).upper(): idx for idx, e in enumerate(CANONICAL_STATION_ENTRIES)
}
CANONICAL_MANUAL_STATION_ORDER: List[str] = [
    str(e["station_id"]) for e in CANONICAL_STATION_ENTRIES if not e.get("is_arg", False)
]
CANONICAL_ARG_STATION_ORDER: List[str] = [
    str(e["station_id"]) for e in CANONICAL_STATION_ENTRIES if e.get("is_arg", False)
]


def get_canonical_rank(station_id: Optional[str]) -> int:
    """Return 0..56 canonical rank for known stations, or 9999 for unknown IDs."""
    if not station_id:
        return 9999
    return CANONICAL_STATION_RANK.get(str(station_id).strip().upper(), 9999)


def sort_records_by_canonical_order(
    items: Sequence[T],
    key: str = "station_id",
    id_getter: Optional[Callable[[T], Optional[str]]] = None,
) -> List[T]:
    """Return a new list sorted by canonical 57-station rank (tie-broken by ID string)."""
    def _extract_id(item: Any) -> str:
        if id_getter is not None:
            return str(id_getter(item) or "")
        if isinstance(item, dict):
            return str(item.get(key) or "")
        return str(getattr(item, key, "") or "")

    return sorted(
        list(items),
        key=lambda item: (get_canonical_rank(_extract_id(item)), _extract_id(item).upper()),
    )


def order_station_columns(
    station_ids: Iterable[str],
    *,
    include_all_canonical: bool = False,
) -> List[str]:
    """Order station IDs strictly by canonical 57-station sequence.

    If `include_all_canonical=True`, returns all 57 canonical IDs (including 5 ARGs at the end)
    followed by any extra unknown IDs not in the canonical 57 list.
    """
    seen_upper: Dict[str, str] = {}
    for sid in station_ids:
        s = str(sid).strip()
        if s:
            seen_upper.setdefault(s.upper(), s)

    if include_all_canonical:
        ordered = [
            seen_upper.get(cid.upper(), cid)
            for cid in CANONICAL_STATION_ORDER
        ]
        canonical_set = set(CANONICAL_STATION_RANK.keys())
        extras = sorted(v for k, v in seen_upper.items() if k not in canonical_set)
        return ordered + extras

    return sorted(
        seen_upper.values(),
        key=lambda s: (get_canonical_rank(s), s.upper()),
    )
