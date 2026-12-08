"""
backend/bulletin_table_service.py

Official BMKG Bulletin Status Table Generator (.docx + HTML/JSON preview)
for DSS-PIK Kepulauan Riau.

Generates an official 3-column colored BMKG warning status table:
  - Header Row: Waspada (#FFFF00), Siaga (#FFA500), Awas (#FF0000), bold black centered
  - Body Row: 3 top-aligned cells listing affected kecamatans grouped by Kabupaten/Kota
    in canonical Kepulauan Riau order with numbered lines:
      1. Kab. Bintan (Bintan Timur, Gunung Kijang, ...)
      2. Kota Tanjungpinang (Bukit Bestari, ...)
  - Columns with 0 kecamatans are left cleanly blank.
  - Font: Arial 11pt, solid black table borders.
"""

from __future__ import annotations

import html
import io
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from docx import Document
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Inches, Pt, RGBColor

from backend.period_service import (
    format_period_label,
    get_last_day_of_month,
)

ROOT_DIR = Path(__file__).resolve().parent.parent
_DATA_KEC_GEOJSON = ROOT_DIR / "data" / "reference" / "boundaries" / "kepri_kecamatan.geojson"
_BUNDLED_KEC_GEOJSON = ROOT_DIR / "backend" / "assets" / "geospatial" / "kepri_kecamatan.geojson"
KECAMATAN_GEOJSON_PATH = _DATA_KEC_GEOJSON if _DATA_KEC_GEOJSON.exists() else _BUNDLED_KEC_GEOJSON

# Canonical Kepulauan Riau Kabupaten/Kota order for official BMKG bulletins
CANONICAL_KABKOT_ORDER: List[Tuple[str, str]] = [
    ("BINTAN", "Kab. Bintan"),
    ("TANJUNGPINANG", "Kota Tanjungpinang"),
    ("KARIMUN", "Kab. Karimun"),
    ("BATAM", "Kota Batam"),
    ("LINGGA", "Kab. Lingga"),
    ("NATUNA", "Kab. Natuna"),
    ("KEPULAUAN ANAMBAS", "Kab. Kepulauan Anambas"),
]

_KABKOT_ALIAS_TO_KEY: Dict[str, str] = {
    "BINTAN": "BINTAN",
    "KAB. BINTAN": "BINTAN",
    "KABUPATEN BINTAN": "BINTAN",
    "TANJUNGPINANG": "TANJUNGPINANG",
    "TANJUNG PINANG": "TANJUNGPINANG",
    "KOTA TANJUNGPINANG": "TANJUNGPINANG",
    "KOTA TANJUNG PINANG": "TANJUNGPINANG",
    "KARIMUN": "KARIMUN",
    "KAB. KARIMUN": "KARIMUN",
    "KABUPATEN KARIMUN": "KARIMUN",
    "BATAM": "BATAM",
    "KOTA BATAM": "BATAM",
    "LINGGA": "LINGGA",
    "KAB. LINGGA": "LINGGA",
    "KABUPATEN LINGGA": "LINGGA",
    "NATUNA": "NATUNA",
    "KAB. NATUNA": "NATUNA",
    "KABUPATEN NATUNA": "NATUNA",
    "KEPULAUAN ANAMBAS": "KEPULAUAN ANAMBAS",
    "ANAMBAS": "KEPULAUAN ANAMBAS",
    "KAB. KEPULAUAN ANAMBAS": "KEPULAUAN ANAMBAS",
    "KABUPATEN KEPULAUAN ANAMBAS": "KEPULAUAN ANAMBAS",
}

_KABKOT_KEY_TO_DISPLAY: Dict[str, str] = dict(CANONICAL_KABKOT_ORDER)
_KABKOT_KEY_RANK: Dict[str, int] = {k: idx for idx, (k, _) in enumerate(CANONICAL_KABKOT_ORDER)}

BULLETIN_COLUMNS: List[Tuple[str, str, str]] = [
    ("WASPADA", "Waspada", "FFFF00"),
    ("SIAGA", "Siaga", "FFA500"),
    ("AWAS", "Awas", "FF0000"),
]


def _normalize_kabkot_display(raw_kabkot: str) -> Tuple[int, str]:
    """
    Normalizes any Kabupaten/Kota string to official BMKG bulletin display label
    (e.g., 'Kabupaten Bintan' -> 'Kab. Bintan', 'KOTA TANJUNGPINANG' -> 'Kota Tanjungpinang')
    and returns (canonical_rank, display_label).
    """
    cleaned = re.sub(r"\s+", " ", str(raw_kabkot or "").strip())
    up = cleaned.upper()
    canonical_key = _KABKOT_ALIAS_TO_KEY.get(up)
    if canonical_key:
        return _KABKOT_KEY_RANK[canonical_key], _KABKOT_KEY_TO_DISPLAY[canonical_key]

    # Normalize generic "Kabupaten X" -> "Kab. X"
    norm = re.sub(r"(?i)^kabupaten\s+", "Kab. ", cleaned)
    norm = re.sub(r"(?i)^kab\.?\s+", "Kab. ", norm)
    norm = re.sub(r"(?i)^kota\s+", "Kota ", norm)
    if norm.isupper():
        norm = norm.title().replace("Kab. ", "Kab. ").replace("Kota ", "Kota ")
    return 99, norm or "Wilayah Lainnya"


def _load_canonical_kecamatan_lookup() -> Dict[str, Dict[str, str]]:
    """
    Loads authoritative 80-kecamatan metadata from GDB-derived GeoJSON
    so kecamatan_id keys resolve cleanly to proper-case kecamatan_name & kabkot.
    """
    lookup: Dict[str, Dict[str, str]] = {}
    if not KECAMATAN_GEOJSON_PATH.is_file():
        return lookup
    try:
        raw = json.loads(KECAMATAN_GEOJSON_PATH.read_text(encoding="utf-8"))
        for feat in raw.get("features", []):
            props = feat.get("properties") or {}
            kid = str(
                props.get("kecamatan_id")
                or f"{props.get('KABKOT', '')}_{props.get('KECAMATAN', '')}".replace(" ", "_")
            ).strip().upper()
            if not kid:
                continue
            kname = str(props.get("WADMKC") or props.get("KECAMATAN") or kid).strip()
            kab = str(props.get("WADMKK") or props.get("KABKOT") or props.get("region_name") or "").strip()
            lookup[kid] = {"kecamatan_id": kid, "kecamatan_name": kname, "kabkot": kab}
    except Exception:
        pass
    return lookup


def _parse_period_heading_parts(
    period_id: str,
    period_title: Optional[str] = None,
) -> Tuple[str, str]:
    """
    Returns (period_label, date_range_text) e.g.:
      ('Dasarian II November 2026', 'tanggal 11 s.d 20')
    """
    pid = str(period_id or "").strip()
    label = str(period_title or "").strip()
    date_range = ""

    m = re.match(r"^(\d{4})-(\d{1,2})-das([123])$", pid, flags=re.IGNORECASE)
    if m:
        year = int(m.group(1))
        month = int(m.group(2))
        das_num = int(m.group(3))
        das_key = f"das{das_num}"
        if not label:
            try:
                label = format_period_label(year, month, das_key)
            except Exception:
                label = pid
        if das_num == 1:
            date_range = "tanggal 1 s.d 10"
        elif das_num == 2:
            date_range = "tanggal 11 s.d 20"
        else:
            last_day = get_last_day_of_month(year, month)
            date_range = f"tanggal 21 s.d {last_day}"
    else:
        if not label:
            label = pid or "Periode Berjalan"
        date_range = ""

    return label, date_range


def _normalize_bulletin_hazard(hazard_type: str) -> str:
    hz = str(hazard_type or "").strip().upper()
    if hz not in ("PDKM", "PDCHT", "AMAN"):
        raise ValueError(f"Jenis peringatan '{hazard_type}' tidak valid. Gunakan 'PDKM', 'PDCHT', atau 'AMAN'.")
    return hz


def build_bulletin_table_data(
    period_id: str,
    hazard_type: str,
    period_title: Optional[str] = None,
    kecamatan_decisions: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Builds structured bulletin heading, intro paragraph, table title, grouped column
    lines, counts, filename, and rich HTML table (ready for MS Word clipboard paste).
    """
    hz = _normalize_bulletin_hazard(hazard_type)
    period_label, date_range = _parse_period_heading_parts(period_id, period_title)
    date_suffix = f" ({date_range})" if date_range else ""

    if hz == "PDCHT":
        heading = f"Peringatan Dini Curah Hujan Tinggi {period_label}{date_suffix}"
        table_title = "Tabel Status Peringatan Dini Curah Hujan Tinggi"
        hazard_phrase = "Curah Hujan Tinggi"
    elif hz == "PDKM":
        heading = f"Peringatan Dini Kekeringan Meteorologis {period_label}{date_suffix}"
        table_title = "Tabel Status Peringatan Dini Kekeringan Meteorologis"
        hazard_phrase = "Kekeringan Meteorologis"
    else:
        heading = f"Status Peringatan Dini Iklim {period_label}{date_suffix}"
        table_title = "Tabel Status Peringatan Dini Iklim"
        hazard_phrase = "Peringatan Dini Iklim"

    kec_lookup = _load_canonical_kecamatan_lookup()

    # Collect affected kecamatans by level -> kabkot -> [kecamatan_name]
    grouped: Dict[str, Dict[Tuple[int, str], List[str]]] = {
        "WASPADA": {},
        "SIAGA": {},
        "AWAS": {},
    }
    counts: Dict[str, int] = {"WASPADA": 0, "SIAGA": 0, "AWAS": 0}

    if hz != "AMAN" and isinstance(kecamatan_decisions, dict):
        for raw_kid, entry in kecamatan_decisions.items():
            kid = str(raw_kid or "").strip().upper()
            if not kid or not isinstance(entry, dict):
                continue

            lvl = str(
                entry.get("classification")
                or entry.get("level")
                or entry.get("status")
                or ""
            ).strip().upper()
            if lvl not in ("WASPADA", "SIAGA", "AWAS"):
                continue

            w_type = str(
                entry.get("warning_type")
                or entry.get("warningType")
                or ""
            ).strip().upper()
            # Include entry if warning_type matches target hazard, or if warning_type was omitted
            if w_type and w_type not in (hz, "NONE"):
                continue
            if w_type == "NONE":
                continue

            meta = kec_lookup.get(kid, {})
            kec_name = str(
                entry.get("kecamatan_name")
                or meta.get("kecamatan_name")
                or kid.split("_", 1)[-1].replace("_", " ").title()
            ).strip()
            raw_kab = str(
                entry.get("kabkot")
                or meta.get("kabkot")
                or (kid.split("_", 1)[0] if "_" in kid else "")
            ).strip()

            kab_key = _normalize_kabkot_display(raw_kab)
            grouped[lvl].setdefault(kab_key, [])
            if kec_name not in grouped[lvl][kab_key]:
                grouped[lvl][kab_key].append(kec_name)
                counts[lvl] += 1

    columns_lines: Dict[str, List[str]] = {}
    columns_structured: Dict[str, List[Dict[str, Any]]] = {}

    for lvl_key, _, _ in BULLETIN_COLUMNS:
        kab_map = grouped[lvl_key]
        sorted_kabs = sorted(kab_map.keys(), key=lambda x: (x[0], x[1]))
        lines: List[str] = []
        items: List[Dict[str, Any]] = []
        for idx, (_, kab_label) in enumerate(sorted_kabs, start=1):
            kecs_sorted = sorted(kab_map[(_, kab_label)], key=lambda s: s.lower())
            line_str = f"{idx}. {kab_label} ({', '.join(kecs_sorted)})"
            lines.append(line_str)
            items.append({
                "number": idx,
                "kabkot": kab_label,
                "kecamatans": kecs_sorted,
                "line": line_str,
            })
        columns_lines[lvl_key] = lines
        columns_structured[lvl_key] = items

    total_affected = counts["WASPADA"] + counts["SIAGA"] + counts["AWAS"]
    is_all_aman = (hz == "AMAN") or (total_affected == 0)

    if is_all_aman:
        intro = (
            "Tidak terdapat potensi peringatan dini "
            "(seluruh 80 kecamatan di Provinsi Kepulauan Riau berstatus AMAN)."
        )
    else:
        intro = (
            f"Peringatan dini {hazard_phrase} dengan kategori Waspada, Siaga, dan Awas "
            "berpotensi terjadi di wilayah sebagaimana tercantum pada tabel berikut:"
        )

    safe_pid = re.sub(r"[^A-Za-z0-9._-]+", "_", str(period_id or "periode").strip()).strip("._-") or "periode"
    filename = f"Tabel_Status_{hz}_{safe_pid}.docx"

    html_snippet = _build_word_pasteable_html(
        heading=heading,
        intro=intro,
        table_title=table_title,
        columns_lines=columns_lines,
    )

    return {
        "period_id": str(period_id or "").strip(),
        "period_label": period_label,
        "date_range": date_range,
        "hazard_type": hz,
        "heading": heading,
        "intro": intro,
        "table_title": table_title,
        "is_all_aman": is_all_aman,
        "total_affected": total_affected,
        "counts": counts,
        "columns": columns_lines,
        "columns_structured": columns_structured,
        "filename": filename,
        "html_table": html_snippet,
    }


def _build_word_pasteable_html(
    heading: str,
    intro: str,
    table_title: str,
    columns_lines: Dict[str, List[str]],
) -> str:
    """Builds clean inline-styled HTML that pastes natively into MS Word with exact borders & fills."""
    header_cells = []
    body_cells = []
    for lvl_key, col_label, hex_color in BULLETIN_COLUMNS:
        header_cells.append(
            f'<th style="width:33.33%;background-color:#{hex_color};color:#000000;'
            f'font-family:Arial,sans-serif;font-size:11pt;font-weight:bold;text-align:center;'
            f'border:1px solid #000000;padding:6px 8px;">{html.escape(col_label)}</th>'
        )
        lines = columns_lines.get(lvl_key) or []
        if lines:
            inner = "".join(
                f'<p style="margin:0 0 4px 0;font-family:Arial,sans-serif;font-size:11pt;line-height:1.35;color:#000000;">'
                f'{html.escape(line)}</p>'
                for line in lines
            )
        else:
            inner = "&nbsp;"
        body_cells.append(
            f'<td style="width:33.33%;vertical-align:top;background-color:#FFFFFF;color:#000000;'
            f'font-family:Arial,sans-serif;font-size:11pt;border:1px solid #000000;padding:6px 8px;">'
            f'{inner}</td>'
        )

    return (
        f'<div style="font-family:Arial,sans-serif;font-size:11pt;color:#000000;">'
        f'<p style="margin:0 0 6px 0;font-weight:bold;font-size:11pt;">{html.escape(heading)}</p>'
        f'<p style="margin:0 0 10px 0;font-size:11pt;text-align:justify;">{html.escape(intro)}</p>'
        f'<p style="margin:0 0 6px 0;font-weight:bold;font-size:11pt;text-align:center;">{html.escape(table_title)}</p>'
        f'<table style="width:100%;border-collapse:collapse;border:1px solid #000000;table-layout:fixed;">'
        f'<thead><tr>{"".join(header_cells)}</tr></thead>'
        f'<tbody><tr>{"".join(body_cells)}</tr></tbody>'
        f'</table>'
        f'</div>'
    )


def _set_cell_shading(cell: Any, hex_fill: str) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    shd = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_fill}"/>')
    tcPr.append(shd)


def _set_cell_margins(cell: Any, top: int = 80, bottom: int = 80, left: int = 120, right: int = 120) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    tcMar = OxmlElement("w:tcMar")
    for side, val in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        node = OxmlElement(f"w:{side}")
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")
        tcMar.append(node)
    tcPr.append(tcMar)


def _set_table_solid_black_borders(table: Any) -> None:
    tblPr = table._tbl.tblPr
    borders = parse_xml(
        f'<w:tblBorders {nsdecls("w")}>'
        '  <w:top w:val="single" w:sz="6" w:space="0" w:color="000000"/>'
        '  <w:left w:val="single" w:sz="6" w:space="0" w:color="000000"/>'
        '  <w:bottom w:val="single" w:sz="6" w:space="0" w:color="000000"/>'
        '  <w:right w:val="single" w:sz="6" w:space="0" w:color="000000"/>'
        '  <w:insideH w:val="single" w:sz="6" w:space="0" w:color="000000"/>'
        '  <w:insideV w:val="single" w:sz="6" w:space="0" w:color="000000"/>'
        '</w:tblBorders>'
    )
    tblPr.append(borders)


def _style_run_arial_11(run: Any, bold: bool = False) -> None:
    run.font.name = "Arial"
    run.font.size = Pt(11)
    run.font.bold = bold
    run.font.color.rgb = RGBColor(0x00, 0x00, 0x00)
    rPr = run._r.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.insert(0, rFonts)
    rFonts.set(qn("w:ascii"), "Arial")
    rFonts.set(qn("w:hAnsi"), "Arial")
    rFonts.set(qn("w:cs"), "Arial")


def generate_bulletin_table_docx(
    period_id: str,
    hazard_type: str,
    period_title: Optional[str] = None,
    kecamatan_decisions: Optional[Dict[str, Any]] = None,
) -> Tuple[bytes, str, Dict[str, Any]]:
    """
    Generates an official BMKG bulletin Word document (.docx) containing:
      - Bold section heading (Arial 11pt)
      - Introductory paragraph (Arial 11pt)
      - Centered bold table title (Arial 11pt)
      - 3-column solid black-bordered table (Waspada #FFFF00, Siaga #FFA500, Awas #FF0000)
        with numbered Kab./Kota + Kecamatan lists in top-aligned cells.
    Returns (docx_bytes, filename, bulletin_data_dict).
    """
    data = build_bulletin_table_data(
        period_id=period_id,
        hazard_type=hazard_type,
        period_title=period_title,
        kecamatan_decisions=kecamatan_decisions,
    )

    doc = Document()

    # Configure default Normal style to Arial 11pt black
    normal_style = doc.styles["Normal"]
    normal_style.font.name = "Arial"
    normal_style.font.size = Pt(11)
    normal_style.font.color.rgb = RGBColor(0x00, 0x00, 0x00)

    # Standard A4 page margins (0.8 in left/right so 3-column table has generous width)
    for section in doc.sections:
        section.page_width = Inches(8.27)
        section.page_height = Inches(11.69)
        section.left_margin = Inches(0.8)
        section.right_margin = Inches(0.8)
        section.top_margin = Inches(0.8)
        section.bottom_margin = Inches(0.8)

    # 1. Section Heading (Bold, Arial 11pt)
    p_head = doc.add_paragraph()
    p_head.paragraph_format.space_before = Pt(0)
    p_head.paragraph_format.space_after = Pt(6)
    r_head = p_head.add_run(data["heading"])
    _style_run_arial_11(r_head, bold=True)

    # 2. Introductory Paragraph (Arial 11pt)
    p_intro = doc.add_paragraph()
    p_intro.paragraph_format.space_before = Pt(0)
    p_intro.paragraph_format.space_after = Pt(10)
    p_intro.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    r_intro = p_intro.add_run(data["intro"])
    _style_run_arial_11(r_intro, bold=False)

    # 3. Centered Bold Table Title (Arial 11pt)
    p_title = doc.add_paragraph()
    p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_title.paragraph_format.space_before = Pt(2)
    p_title.paragraph_format.space_after = Pt(6)
    r_title = p_title.add_run(data["table_title"])
    _style_run_arial_11(r_title, bold=True)

    # 4. 3-Column Table with Solid Black Borders
    table = doc.add_table(rows=2, cols=3)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    _set_table_solid_black_borders(table)

    col_width = Inches(2.22)  # 3 * 2.22 = 6.66 in inside 6.67 in printable width

    # Header Row (Bold, Centered, Black text, Official BMKG fills)
    hdr_row = table.rows[0]
    for col_idx, (_, col_label, hex_fill) in enumerate(BULLETIN_COLUMNS):
        cell = hdr_row.cells[col_idx]
        cell.width = col_width
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        _set_cell_shading(cell, hex_fill)
        _set_cell_margins(cell, top=80, bottom=80, left=100, right=100)
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(0)
        run = p.add_run(col_label)
        _style_run_arial_11(run, bold=True)

    # Body Row (1 data row, 3 top-aligned cells; cleanly blank when 0 kecamatans)
    body_row = table.rows[1]
    for col_idx, (lvl_key, _, _) in enumerate(BULLETIN_COLUMNS):
        cell = body_row.cells[col_idx]
        cell.width = col_width
        cell.vertical_alignment = WD_ALIGN_VERTICAL.TOP
        _set_cell_margins(cell, top=80, bottom=80, left=100, right=100)
        lines = data["columns"].get(lvl_key) or []
        if not lines:
            p = cell.paragraphs[0]
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            run = p.add_run("")
            _style_run_arial_11(run, bold=False)
        else:
            for line_idx, line_text in enumerate(lines):
                p = cell.paragraphs[0] if line_idx == 0 else cell.add_paragraph()
                p.alignment = WD_ALIGN_PARAGRAPH.LEFT
                p.paragraph_format.space_before = Pt(0)
                p.paragraph_format.space_after = Pt(3 if line_idx < len(lines) - 1 else 0)
                run = p.add_run(line_text)
                _style_run_arial_11(run, bold=False)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue(), data["filename"], data
