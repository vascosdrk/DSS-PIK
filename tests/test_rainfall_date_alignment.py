"""
Permanent integrity & regression tests for historical rainfall date alignment (+1 day fix).

Verifies:
1. Unit behavior of scripts/realign_historical_rainfall_dates.py:
   - Dry-run makes zero DB writes and detects seams + duplicates accurately.
   - Atomic execution deletes seam duplicate, shifts rows in strictly descending order
     without (station_id, observation_date) key collisions, restores clipped 1981-01-01 rows,
     and records MIGRATION_CH_REALIGN_PLUS1D_V1.
   - Idempotency guard refuses to shift a second time (ALREADY_ALIGNED, 0 mutations).
2. Live aligned MariaDB invariants (when local DB is reachable):
   - All 57 stations have DAY(MIN(observation_date)) == 1 (zero end-of-month starts).
   - Generated year/month/day columns match observation_date 100%.
   - Ground-truth start-of-record & Jul–Aug 2026 seam values match Timeseries_Kepri.xlsx
     and raw regency Excel files (seam duplicate eliminated).
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import pytest

from scripts.realign_historical_rainfall_dates import (
    MIGRATION_BATCH_ID,
    RESTORED_1981_01_01_ROWS,
    check_alignment_state,
    open_connection,
    resolve_db_config,
    run_realignment,
)


# ---------------------------------------------------------------------------
# Lightweight in-memory MariaDB simulator for isolated unit testing
# ---------------------------------------------------------------------------
class _FakeCursor:
    def __init__(self, conn: "_FakeConn"):
        self.conn = conn
        self._rows: List[Dict[str, Any]] = []
        self.rowcount: int = 0

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def execute(self, sql: str, params: Tuple[Any, ...] = ()):
        s = " ".join(sql.split())
        self.conn.executed_sql.append((s, params))
        self._rows = []
        self.rowcount = 0

        # 1. History marker check
        if "FROM cews_ingestion_history" in s and "batch_id = %s" in s:
            bid = params[0]
            matches = [
                h for h in self.conn.history
                if h["batch_id"] == bid and str(h.get("status", "")).upper() == "COMMITTED"
            ]
            self._rows = matches[-1:]
            return

        # 2. History insert
        if s.startswith("INSERT INTO cews_ingestion_history"):
            self.conn.history.append({
                "id": len(self.conn.history) + 1,
                "batch_id": params[0],
                "data_type": params[1],
                "file_name": params[2],
                "date_range_start": params[3],
                "date_range_end": params[4],
                "total_records": params[5],
                "new_records": params[6],
                "updated_records": params[7],
                "identical_records": params[8],
                "status": params[9],
                "parser_version": params[10],
                "backup_reference": params[11],
                "operator": params[12],
                "notes": params[13],
                "created_at": datetime.now(),
            })
            self.rowcount = 1
            return

        # 3. Station bounds GROUP BY station_id
        if "MIN(observation_date) AS min_date" in s and "GROUP BY station_id" in s:
            by_st: Dict[str, List[Dict[str, Any]]] = {}
            for r in self.conn.rows.values():
                by_st.setdefault(r["station_id"], []).append(r)
            out = []
            for sid in sorted(by_st):
                ds = [r["observation_date"] for r in by_st[sid]]
                out.append({
                    "station_id": sid,
                    "min_date": min(ds),
                    "max_date": max(ds),
                    "cnt": len(ds),
                })
            self._rows = out
            return

        # 4. 1981-01-01 sentinel lookup
        if "station_id IN ('21720201A', '21040101A') AND observation_date = '1981-01-01'" in s:
            for sid in ("21720201A", "21040101A"):
                r = self.conn.rows.get((sid, date(1981, 1, 1)))
                if r:
                    self._rows.append({
                        "station_id": sid,
                        "rainfall_mm": r["rainfall_mm"],
                        "obs_status": r["obs_status"],
                    })
            return

        # 5. Seam probe query
        if "AS aug_zero_cnt" in s:
            seam_m = params[0]
            aug_s, aug_e = params[2], params[3]
            seam_a = params[7]
            by_st: Dict[str, List[Dict[str, Any]]] = {}
            for r in self.conn.rows.values():
                if seam_m <= r["observation_date"] <= seam_a + timedelta(days=1):
                    by_st.setdefault(r["station_id"], []).append(r)
            out = []
            for sid, rlist in by_st.items():
                r_m = next((x for x in rlist if x["observation_date"] == seam_m), None)
                aug_rows = [x for x in rlist if aug_s <= x["observation_date"] <= aug_e]
                out.append({
                    "station_id": sid,
                    "seam_m_op": r_m["operational_source"] if r_m else None,
                    "seam_m_upd": r_m["updated_at"] if r_m else None,
                    "aug_zero_cnt": sum(1 for x in aug_rows if x["obs_status"] == "OBSERVED_ZERO"),
                    "aug_max_upd": max((x["updated_at"] for x in aug_rows), default=None),
                    "has_m_seam": 1 if r_m else 0,
                    "has_a_seam": 1 if any(x["observation_date"] == seam_a for x in rlist) else 0,
                })
            self._rows = out
            return

        # 6. Seam duplicate join
        if "JOIN cews_rainfall_daily b ON a.station_id = b.station_id" in s:
            d1, d2 = params[0], params[1]
            sids = sorted({k[0] for k in self.conn.rows})
            out = []
            for sid in sids:
                a = self.conn.rows.get((sid, d1))
                b = self.conn.rows.get((sid, d2))
                if not a or not b:
                    continue
                same_rain = (a["rainfall_mm"] is not None and a["rainfall_mm"] > 0 and a["rainfall_mm"] == b["rainfall_mm"])
                same_ttu = (a["obs_status"] == "TTU" and b["obs_status"] == "TTU")
                if same_rain or same_ttu:
                    out.append({
                        "station_id": sid,
                        "d_seam": a["rainfall_mm"],
                        "s_seam": a["obs_status"],
                        "d_next": b["rainfall_mm"],
                        "s_next": b["obs_status"],
                    })
            self._rows = out
            return

        # 7. Per-station shift count
        if "AS shift_cnt" in s and "AS seam_row_cnt" in s:
            seam_d, sid, seam_d2 = params
            matching = [
                r for r in self.conn.rows.values()
                if r["station_id"] == sid and date(1981, 1, 1) <= r["observation_date"] <= seam_d2
            ]
            self._rows = [{
                "shift_cnt": len(matching),
                "seam_row_cnt": sum(1 for r in matching if r["observation_date"] == seam_d),
            }]
            return

        # 8. DELETE seam row
        if s.startswith("DELETE FROM cews_rainfall_daily WHERE station_id = %s AND observation_date = %s"):
            sid, dt = params
            if (sid, dt) in self.conn.rows:
                del self.conn.rows[(sid, dt)]
                self.rowcount = 1
            return

        # 9. UPDATE descending +1 day (enforces strict unique key check!)
        if s.startswith("UPDATE cews_rainfall_daily SET observation_date = DATE_ADD(observation_date, INTERVAL 1 DAY)"):
            assert "ORDER BY observation_date DESC" in s, "UPDATE MUST use ORDER BY observation_date DESC"
            sid, seam_d = params
            targets = sorted(
                [
                    r for r in self.conn.rows.values()
                    if r["station_id"] == sid and date(1981, 1, 1) <= r["observation_date"] < seam_d
                ],
                key=lambda x: x["observation_date"],
                reverse=True,
            )
            for r in targets:
                old_k = (sid, r["observation_date"])
                new_d = r["observation_date"] + timedelta(days=1)
                new_k = (sid, new_d)
                if new_k in self.conn.rows:
                    raise RuntimeError(f"Duplicate entry for uq_station_date: {new_k}")
                del self.conn.rows[old_k]
                r["observation_date"] = new_d
                r["year"], r["month"], r["day"] = new_d.year, new_d.month, new_d.day
                self.conn.rows[new_k] = r
                self.rowcount += 1
            return

        # 10. INSERT restored 1981-01-01 row
        if s.startswith("INSERT INTO cews_rainfall_daily"):
            sid, dt = params[0], params[1]
            if (sid, dt) in self.conn.rows:
                raise RuntimeError(f"Duplicate entry for uq_station_date: {(sid, dt)}")
            self.conn.rows[(sid, dt)] = {
                "station_id": sid,
                "observation_date": dt,
                "rainfall_mm": params[2],
                "obs_status": params[3],
                "original_symbol": params[4],
                "is_observed": params[5],
                "is_gap_filled": params[6],
                "is_missing": params[7],
                "data_quality": params[8],
                "operational_source": params[9],
                "rainfall_source": params[10],
                "year": dt.year,
                "month": dt.month,
                "day": dt.day,
                "updated_at": datetime.now(),
            }
            self.rowcount = 1
            return

        # 11. YMD consistency check
        if "AS bad_ymd" in s:
            bad = sum(
                1 for r in self.conn.rows.values()
                if (r["year"], r["month"], r["day"]) != (r["observation_date"].year, r["observation_date"].month, r["observation_date"].day)
            )
            self._rows = [{"bad_ymd": bad}]
            return

        # 12. Point lookup for sentinels
        if "SELECT rainfall_mm FROM cews_rainfall_daily WHERE station_id=" in s:
            if "station_id='21050101A'" in s:
                sid, dt = "21050101A", params[0]
            else:
                sid, dt = params[0], params[1]
            r = self.conn.rows.get((sid, dt))
            if r:
                self._rows = [{"rainfall_mm": r["rainfall_mm"]}]
            return

        raise NotImplementedError(f"Unhandled SQL in FakeCursor: {s}")


class _FakeConn:
    def __init__(self, rows: List[Dict[str, Any]]):
        self.rows: Dict[Tuple[str, date], Dict[str, Any]] = {}
        for r in rows:
            d = r["observation_date"]
            item = dict(r)
            item.setdefault("year", d.year)
            item.setdefault("month", d.month)
            item.setdefault("day", d.day)
            self.rows[(r["station_id"], d)] = item
        self.history: List[Dict[str, Any]] = []
        self.executed_sql: List[Tuple[str, Tuple[Any, ...]]] = []
        self.committed = 0
        self.rolled_back = 0

    def cursor(self):
        return _FakeCursor(self)

    def commit(self):
        self.committed += 1

    def rollback(self):
        self.rolled_back += 1


def _build_shifted_fixture_conn() -> _FakeConn:
    """Build a realistic shifted (-1 day) fixture covering all 6 sentinel stations & both seams."""
    seed_t = datetime(2026, 11, 4, 22, 3, 56)
    upload_t = datetime(2026, 11, 6, 9, 40, 0)
    rows = []

    def add(sid, dt, mm, status="OBSERVED_VALID", op="RAW", upd=seed_t):
        rows.append({
            "station_id": sid,
            "observation_date": dt,
            "rainfall_mm": mm,
            "obs_status": status,
            "operational_source": op,
            "updated_at": upd,
        })

    # 21720201A (RHF): clipped 1981-01-01 (60.0 lost), shifted -1d through 2026-07-31, unshifted 08-01+
    for dt, mm in [
        (date(1981, 1, 1), 0.0),
        (date(1981, 1, 2), 5.0),
        (date(1981, 1, 3), 0.0),
        (date(1981, 1, 4), 1.0),
        (date(1981, 1, 5), 7.0),
        (date(2026, 7, 30), 0.2),
        (date(2026, 7, 31), 0.0),
    ]:
        add("21720201A", dt, mm, "OBSERVED_VALID", "RAW", seed_t)
    add("21720201A", date(2026, 8, 1), 0.0, "OBSERVED_ZERO", None, upload_t)

    # 21040101A (Dabo): clipped 1981-01-01 (0.0 lost)
    for dt, mm in [(date(1981, 1, 1), 8.3), (date(1981, 1, 2), 0.0), (date(1981, 1, 3), 3.1), (date(2026, 7, 31), 0.0)]:
        add("21040101A", dt, mm, "OBSERVED_VALID", "RAW", seed_t)
    add("21040101A", date(2026, 8, 1), 0.0, "OBSERVED_ZERO", None, upload_t)

    # 21050101A (Tarempa): starts 1990-12-31=7.5 + duplicated 2.0 on 2026-07-31 & 2026-08-01
    for dt, mm in [
        (date(1990, 12, 31), 7.5),
        (date(1991, 1, 1), 0.0),
        (date(1991, 1, 3), 2.0),
        (date(2026, 7, 29), 15.4),
        (date(2026, 7, 30), 8.8),
        (date(2026, 7, 31), 2.0),
    ]:
        add("21050101A", dt, mm, "OBSERVED_VALID", "CALIBRATED", seed_t)
    add("21050101A", date(2026, 8, 1), 2.0, "OBSERVED_VALID", None, upload_t)
    add("21050101A", date(2026, 8, 2), 45.2, "OBSERVED_VALID", None, upload_t)
    add("21050101A", date(2026, 8, 3), 0.0, "OBSERVED_ZERO", None, upload_t)

    # 21010401A (Kawal): starts 2011-09-30=17.5 + TTU seam duplicate
    for dt, mm, st in [
        (date(2011, 9, 30), 17.5, "OBSERVED_VALID"),
        (date(2011, 10, 3), 111.0, "OBSERVED_VALID"),
        (date(2026, 7, 29), 1.0, "OBSERVED_VALID"),
        (date(2026, 7, 31), 0.0, "TTU"),
    ]:
        add("21010401A", dt, mm, st, "CALIBRATED", seed_t)
    add("21010401A", date(2026, 8, 1), 0.0, "TTU", None, upload_t)
    add("21010401A", date(2026, 8, 2), 0.0, "OBSERVED_ZERO", None, upload_t)

    # 21020201A (Tj. Batu): starts 2010-12-31=0.0
    add("21020201A", date(2010, 12, 31), 0.0, "OBSERVED_VALID", "CALIBRATED", seed_t)
    add("21020201A", date(2026, 7, 31), 0.0, "OBSERVED_VALID", "CALIBRATED", seed_t)
    add("21020201A", date(2026, 8, 1), 0.0, "OBSERVED_ZERO", None, upload_t)

    # 21010603B (ARG Bintan Timur): starts 2023-02-28=249.0, un-overwritten through 2026-08-25
    add("21010603B", date(2023, 2, 28), 249.0, "OBSERVED_VALID", "RAW", seed_t)
    add("21010603B", date(2026, 8, 24), None, "MISSING_INTERNAL", None, seed_t)
    add("21010603B", date(2026, 8, 25), None, "MISSING_INTERNAL", None, seed_t)
    add("21010603B", date(2026, 8, 26), 0.0, "OBSERVED_VALID", "RAW", seed_t)

    return _FakeConn(rows)


# ---------------------------------------------------------------------------
# Unit Tests (Always Run — No External DB Required)
# ---------------------------------------------------------------------------
def test_dry_run_detects_seams_and_makes_no_writes():
    conn = _build_shifted_fixture_conn()
    res = run_realignment(conn, dry_run=True)

    assert res["status"] == "DRY_RUN_READY"
    assert res["dry_run"] is True
    assert res["seam_groups"] == {"2026-07-31": 5, "2026-08-25": 1}
    assert res["seam_duplicates_detected"] == 2  # 21050101A (2.0) & 21010401A (TTU)
    assert conn.committed == 0
    assert not any(
        sql.startswith(("DELETE", "UPDATE", "INSERT")) for sql, _ in conn.executed_sql
    )


def test_execute_descending_shift_restores_1981_and_deduplicates_seam():
    conn = _build_shifted_fixture_conn()
    res = run_realignment(conn, dry_run=False, backup_reference="test-backup")

    assert res["status"] == "EXECUTED_AND_VERIFIED"
    assert conn.committed == 1
    assert conn.rolled_back == 0
    assert res["restored_1981_01_01_rows"] == 2
    assert res["verification"]["passed"] is True
    assert res["verification"]["day_01_starts"] == 6

    # Verify restored 1981-01-01 values & shifted sequence
    assert conn.rows[("21720201A", date(1981, 1, 1))]["rainfall_mm"] == 60.0
    assert conn.rows[("21720201A", date(1981, 1, 3))]["rainfall_mm"] == 5.0
    assert conn.rows[("21040101A", date(1981, 1, 1))]["rainfall_mm"] == 0.0
    assert conn.rows[("21040101A", date(1981, 1, 2))]["rainfall_mm"] == 8.3

    # Verify seam deduplication on 21050101A
    assert conn.rows[("21050101A", date(2026, 7, 30))]["rainfall_mm"] == 15.4
    assert conn.rows[("21050101A", date(2026, 7, 31))]["rainfall_mm"] == 8.8
    assert conn.rows[("21050101A", date(2026, 8, 1))]["rainfall_mm"] == 2.0
    assert conn.rows[("21050101A", date(2026, 8, 2))]["rainfall_mm"] == 45.2

    # Verify ARG starts 2023-03-01 = 249.0
    assert ("21010603B", date(2023, 2, 28)) not in conn.rows
    assert conn.rows[("21010603B", date(2023, 3, 1))]["rainfall_mm"] == 249.0

    # Verify audit marker written
    assert any(h["batch_id"] == MIGRATION_BATCH_ID and h["status"] == "COMMITTED" for h in conn.history)


def test_idempotency_guard_prevents_double_shift():
    conn = _build_shifted_fixture_conn()
    first = run_realignment(conn, dry_run=False)
    assert first["status"] == "EXECUTED_AND_VERIFIED"

    sql_count_before = len(conn.executed_sql)
    second = run_realignment(conn, dry_run=False)
    assert second["status"] == "ALREADY_ALIGNED"
    assert second["changed_rows"] == 0
    assert conn.committed == 1  # No second commit
    new_sqls = [s for s, _ in conn.executed_sql[sql_count_before:]]
    assert not any(s.startswith(("DELETE", "UPDATE", "INSERT")) for s in new_sqls)


# ---------------------------------------------------------------------------
# Live Local MariaDB Integrity Tests
# ---------------------------------------------------------------------------
def _try_live_db():
    cfg = resolve_db_config()
    try:
        return open_connection(cfg)
    except Exception as exc:
        pytest.skip(f"Local MariaDB not reachable ({exc})")


def test_live_db_all_57_stations_start_on_day_01_and_ymd_match():
    conn = _try_live_db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT station_id, MIN(observation_date) AS min_date
                FROM cews_rainfall_daily
                GROUP BY station_id
                ORDER BY station_id
                """
            )
            bounds = cur.fetchall()
            assert len(bounds) == 57
            non_day_01 = [(r["station_id"], str(r["min_date"])) for r in bounds if r["min_date"].day != 1]
            assert non_day_01 == [], f"Stations not starting on day 01: {non_day_01}"

            cur.execute(
                """
                SELECT COUNT(*) AS bad_ymd
                FROM cews_rainfall_daily
                WHERE year != YEAR(observation_date)
                   OR month != MONTH(observation_date)
                   OR day != DAY(observation_date)
                """
            )
            assert int(cur.fetchone()["bad_ymd"]) == 0
    finally:
        conn.close()


def test_live_db_ground_truth_start_and_seam_values():
    conn = _try_live_db()
    try:
        checks = [
            # Start-of-record restored & aligned (Timeseries_Kepri.xlsx)
            ("21720201A", date(1981, 1, 1), 60.0),
            ("21720201A", date(1981, 1, 2), 0.0),
            ("21720201A", date(1981, 1, 3), 5.0),
            ("21720201A", date(1981, 1, 5), 1.0),
            ("21720201A", date(1981, 1, 6), 7.0),
            ("21040101A", date(1981, 1, 1), 0.0),
            ("21040101A", date(1981, 1, 2), 8.3),
            ("21040101A", date(1981, 1, 4), 3.1),
            ("21050101A", date(1991, 1, 1), 7.5),
            ("21050101A", date(1991, 1, 4), 2.0),
            ("21010401A", date(2011, 10, 1), 17.5),
            ("21010401A", date(2011, 10, 4), 111.0),
            ("21020201A", date(2011, 1, 1), 0.0),
            ("21010603B", date(2023, 3, 1), 249.0),
            # Jul–Aug 2026 seam (duplicate eliminated!)
            ("21050101A", date(2026, 7, 30), 15.4),
            ("21050101A", date(2026, 7, 31), 8.8),
            ("21050101A", date(2026, 8, 1), 2.0),
            ("21050101A", date(2026, 8, 2), 45.2),
            ("21010401A", date(2026, 7, 30), 1.0),
            ("21010401A", date(2026, 8, 3), 6.0),
            ("21020201A", date(2026, 8, 5), 2.5),
            # ARG_2026.xlsx alignment (Aug 2026)
            ("21010802B", date(2026, 7, 29), 2.8),
            ("21010802B", date(2026, 7, 30), 19.2),
            ("21010802B", date(2026, 7, 31), 19.6),
            ("21710501B", date(2026, 8, 1), 7.8),
            ("21020402B", date(2026, 8, 4), 36.6),
            ("21020402B", date(2026, 8, 7), 1.8),
        ]
        with conn.cursor() as cur:
            for sid, dt, expected in checks:
                cur.execute(
                    "SELECT rainfall_mm FROM cews_rainfall_daily WHERE station_id=%s AND observation_date=%s",
                    (sid, dt),
                )
                row = cur.fetchone()
                assert row is not None, f"Missing row for {sid} on {dt}"
                assert abs(float(row["rainfall_mm"]) - expected) < 0.01, (
                    f"Mismatch for {sid} on {dt}: expected {expected}, got {row['rainfall_mm']}"
                )

            # Confirm migration marker & idempotent ALREADY_ALIGNED state
            state = check_alignment_state(cur)
            assert state["state"] == "ALREADY_ALIGNED"
            assert state["marker_exists"] is True
    finally:
        conn.close()
