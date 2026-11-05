"""Session file (.sroi, JSON): everything needed to reopen a project."""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field

VERSION = 1

DEFAULT_COLORS = {          # merge colours by metadata channel name (RGB)
    "DAPI": (0, 0, 255),
    "SpGreen": (0, 255, 0),
    "SpOrange": (255, 128, 0),
    "SpRed": (255, 0, 0),
    "Cy5.5": (255, 0, 255),
}


@dataclass
class Roi:
    name: str
    width_um: float
    height_um: float
    cx_um: float                    # centre on the reference slide, in its um coordinates
    cy_um: float
    rotation_deg: float = 0.0
    lock_aspect: bool = True


@dataclass
class Placement:
    """Rigid map from the reference slide to one slide: p_target = R(theta) F p_ref + (bx, by), in um.

    F mirrors x when flip is set. Every ROI of that slide is derived from the reference ROIs
    through this one transform (see geometry.target_pose), so editing ROIs on the reference
    never leaves stale placements.
    """
    flip: bool = False
    theta_deg: float = 0.0
    bx_um: float = 0.0
    by_um: float = 0.0
    confidence: float | None = None
    accepted: bool = False          # the user confirmed or fixed it by hand
    auto: dict = field(default_factory=dict)   # the automatic result, kept for "reset to auto"
    # Per-ROI correction on top of the global transform, keyed by ROI name:
    # [dx_um, dy_um, drot_deg, score_before, score_after], in the target slide's own frame.
    local: dict = field(default_factory=dict)
    auto_local: dict = field(default_factory=dict)


@dataclass
class ExportOptions:
    overview: bool = True
    overview_width_px: int = 2000
    n_rois: int = 1
    channels: list[str] = field(default_factory=list)   # empty = all found
    merge: bool = True
    fmt: str = "tiff"               # "tiff", "png", "jpg"
    bit_depth: int = 16             # 16 or 8 (jpg is always 8)
    contrast: str = "fixed"         # "fixed" (set on reference) or "auto"
    auto_percentiles: tuple[float, float] = (0.1, 99.9)
    fixed_limits: dict[str, tuple[float, float]] = field(default_factory=dict)
    colors: dict[str, tuple[int, int, int]] = field(default_factory=lambda: dict(DEFAULT_COLORS))
    output_dir: str = ""


@dataclass
class Project:
    folder: str = ""
    csv_path: str = ""
    selected: list[str] = field(default_factory=list)       # "Image_02" or "Image_23#2" for region 2
    sheet_overrides: dict[str, int] = field(default_factory=dict)
    options: ExportOptions = field(default_factory=ExportOptions)
    reference: str = ""
    rois: list[Roi] = field(default_factory=list)
    placements: dict[str, Placement] = field(default_factory=dict)   # slide key -> transform from the reference
    version: int = VERSION

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Project":
        if d.get("version", 0) > VERSION:
            raise ValueError("This project was saved by a newer version of the app.")
        o = d.get("options", {})
        opts = ExportOptions(**{k: _tuplify(k, v) for k, v in o.items() if k in ExportOptions.__dataclass_fields__})
        return cls(
            folder=d.get("folder", ""),
            csv_path=d.get("csv_path", ""),
            selected=list(d.get("selected", [])),
            sheet_overrides={k: int(v) for k, v in d.get("sheet_overrides", {}).items()},
            options=opts,
            reference=d.get("reference", ""),
            rois=[Roi(**r) for r in d.get("rois", [])],
            placements={k: Placement(**p) for k, p in d.get("placements", {}).items()},
        )

    def missing_paths(self) -> list[str]:
        """Paths the project refers to that no longer exist (offer to relocate)."""
        return [p for p in (self.folder, self.csv_path) if p and not os.path.exists(p)]


def _tuplify(key, v):
    if key in ("auto_percentiles",):
        return tuple(v)
    if key in ("fixed_limits", "colors"):
        return {k: tuple(x) for k, x in v.items()}
    return v


def save_project(p: Project, path: str) -> None:
    """Atomic write so a crash never leaves a half-written session."""
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=d, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(p.to_dict(), f, indent=2)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def load_project(path: str) -> Project:
    with open(path, "r", encoding="utf-8") as f:
        return Project.from_dict(json.load(f))


def recent_file() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "SlideRoiExporter", "recent.json")


def add_recent(path: str, keep: int = 10) -> None:
    rf = recent_file()
    os.makedirs(os.path.dirname(rf), exist_ok=True)
    items = get_recent()
    path = os.path.abspath(path)
    items = [path] + [p for p in items if p != path]
    with open(rf, "w", encoding="utf-8") as f:
        json.dump(items[:keep], f)


def get_recent() -> list[str]:
    try:
        with open(recent_file(), "r", encoding="utf-8") as f:
            return [p for p in json.load(f) if os.path.exists(p)]
    except (OSError, ValueError):
        return []
