"""Study sheet (CSV): loading, slide matching, channel renaming, file names."""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field

_KEY_RE = re.compile(r"^(.*?)[\s_\-]*0*(\d+)$")


def slide_key(name: str) -> tuple[str, int]:
    """Canonical key so Image, Image-01, image_1 and Image_01.vsi all line up.

    A name with no trailing number (plain "Image") is number 0, the same slot
    the scanner gives its first file.
    """
    s = name.strip()
    if s.lower().endswith(".vsi"):
        s = s[:-4]
    m = _KEY_RE.match(s)
    if m:
        prefix, num = m.group(1), int(m.group(2))
    else:
        prefix, num = s, 0
    return re.sub(r"[\s_\-]+", "", prefix).lower(), num


def _norm_col(c: str) -> str:
    return re.sub(r"[\s_\-]+", "", c).lower()


def norm_channel(name: str) -> str:
    return re.sub(r"[^a-z0-9.]", "", name.lower())


@dataclass
class Row:
    index: int
    values: dict[str, str]

    def get(self, *cols: str) -> str:
        for c in cols:
            for k, v in self.values.items():
                if _norm_col(k) == _norm_col(c) and v.strip():
                    return v.strip()
        return ""


@dataclass
class Sheet:
    path: str
    columns: list[str]
    rows: list[Row]
    channel_columns: dict[str, str] = field(default_factory=dict)  # "Ch_SpOrange" -> "SpOrange"

    @property
    def has_slide_id(self) -> bool:
        return any(_norm_col(c) == "slideid" for c in self.columns)


def load_sheet(path: str) -> Sheet:
    """Read a CSV/TSV (delimiter sniffed, BOM tolerated, blank lines skipped)."""
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        text = f.read()
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",\t;")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    table = [r for r in reader if any(c.strip() for c in r)]
    if not table:
        raise ValueError("The sheet is empty.")
    columns = [c.strip() for c in table[0]]
    rows = []
    for i, r in enumerate(table[1:]):
        r = r + [""] * (len(columns) - len(r))
        rows.append(Row(i, {columns[j]: r[j].strip() for j in range(len(columns))}))
    sheet = Sheet(path, columns, rows)
    if not sheet.has_slide_id:
        raise ValueError('The sheet needs a "Slide ID" column.')
    for c in columns:
        m = re.match(r"^ch[_\s]+(.+)$", c, re.I)
        if m:
            sheet.channel_columns[c] = m.group(1).strip()
    return sheet


@dataclass
class Match:
    slide: str                      # slide file stem, e.g. "Image_02"
    row: Row | None
    status: str                     # "matched", "no row", "manual", "duplicate"


@dataclass
class MatchResult:
    matches: list[Match]
    unmatched_rows: list[Row]

    def for_slide(self, slide: str) -> Match | None:
        return next((m for m in self.matches if m.slide == slide), None)


def match_slides(slide_names: list[str], sheet: Sheet | None,
                 overrides: dict[str, int] | None = None) -> MatchResult:
    """Pair slides with sheet rows by canonical key.

    overrides maps slide name -> row index for manual re-links.  If several
    rows share a key the first is used and the slide is marked "duplicate".
    """
    overrides = overrides or {}
    if sheet is None:
        return MatchResult([Match(s, None, "no row") for s in slide_names], [])
    by_key: dict[tuple, list[Row]] = {}
    for r in sheet.rows:
        sid = r.get("Slide ID")
        if sid:
            by_key.setdefault(slide_key(sid), []).append(r)
    used: set[int] = set()
    matches = []
    for s in slide_names:
        if s in overrides and 0 <= overrides[s] < len(sheet.rows):
            row = sheet.rows[overrides[s]]
            matches.append(Match(s, row, "manual"))
            used.add(row.index)
            continue
        cands = by_key.get(slide_key(s), [])
        if not cands:
            matches.append(Match(s, None, "no row"))
        else:
            matches.append(Match(s, cands[0], "duplicate" if len(cands) > 1 else "matched"))
            used.update(c.index for c in cands)
    unmatched = [r for r in sheet.rows if r.index not in used and r.get("Slide ID")]
    return MatchResult(matches, unmatched)


def channel_label(channel: str, row: Row | None, sheet: Sheet | None) -> str:
    """Name used in files: the sheet's Ch_<name> value if present, else the metadata name."""
    if row is not None and sheet is not None:
        for col, meta_name in sheet.channel_columns.items():
            if norm_channel(meta_name) == norm_channel(channel):
                v = row.values.get(col, "").strip()
                if v:
                    return v
    return channel


_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def safe(s: str) -> str:
    s = _ILLEGAL.sub("_", s).strip(" .")
    return re.sub(r"\s+", "_", s)


def filename(slide: str, row: Row | None, channel_label_: str, ext: str, *,
             roi: int | None = None, region: int | None = None) -> str:
    """G{Group}_S{Sample}_{Slide}[_R{n}]_{Channel}_ROI{n}.ext  (overview when roi is None).

    Group/sample parts are left out when the sheet has no value for them.
    """
    parts = []
    if row is not None:
        g, s = row.get("Group ID"), row.get("Sample ID")
        if g:
            parts.append(f"G{safe(g)}")
        if s:
            parts.append(f"S{safe(s)}")
    parts.append(safe(slide))
    if region is not None:
        parts.append(f"R{region}")
    parts.append(safe(channel_label_))
    parts.append(f"ROI{roi}" if roi is not None else "Overview")
    return "_".join(parts) + "." + ext.lstrip(".")
