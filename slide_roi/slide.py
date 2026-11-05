"""High-level access to a .vsi slide: its scan regions and their pixels."""
from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass, field

import numpy as np

from .ets import TILE, EtsFile
from .vsi import StackMeta, parse_vsi


def natural_key(s: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


@dataclass
class Region:
    """One imaged stack (label, overview or a scan region) of a slide."""
    slide_path: str
    stack_dir: str
    ets_path: str
    kind: str                       # "scan", "overview" or "label"
    name: str
    width: int                      # level-0 pixels
    height: int
    pixel_size_um: tuple[float, float]
    channel_names: list[str]
    index: int = 0                  # 1-based among scan regions of the slide
    _ets: EtsFile | None = field(default=None, repr=False)

    @property
    def ets(self) -> EtsFile:
        if self._ets is None:
            self._ets = EtsFile(self.ets_path)
        return self._ets

    @property
    def n_channels(self) -> int:
        return len(self.channel_names)

    @property
    def n_levels(self) -> int:
        return self.ets.n_levels

    @property
    def um_per_px(self) -> float:
        return float(sum(self.pixel_size_um) / 2)

    @property
    def size_um(self) -> tuple[float, float]:
        return self.width * self.pixel_size_um[0], self.height * self.pixel_size_um[1]

    def level_size(self, level: int) -> tuple[int, int]:
        f = 2 ** level
        return math.ceil(self.width / f), math.ceil(self.height / f)

    def read(self, level: int, channel: int, x0: int, y0: int, w: int, h: int) -> np.ndarray:
        """Rectangle in level-`level` pixel coordinates for one channel."""
        return self.ets.read(level, channel, x0, y0, w, h)

    def level_for_max_dim(self, max_dim: int) -> int:
        """Finest level whose longer side is <= max_dim (or the coarsest level)."""
        for lvl in range(self.n_levels):
            if max(self.level_size(lvl)) <= max_dim:
                return lvl
        return self.n_levels - 1

    def preview(self, channel: int = 0, max_dim: int = 1600) -> tuple[np.ndarray, int]:
        """Whole-region image at a coarse level; returns (array, level)."""
        lvl = self.level_for_max_dim(max_dim)
        w, h = self.level_size(lvl)
        return self.read(lvl, channel, 0, 0, w, h), lvl


@dataclass
class Slide:
    path: str
    regions: list[Region]

    @property
    def name(self) -> str:
        return os.path.splitext(os.path.basename(self.path))[0]

    @property
    def scans(self) -> list[Region]:
        return [r for r in self.regions if r.kind == "scan"]


def _ets_candidates(stack_dir: str) -> list[str]:
    out = []
    for fn in sorted(os.listdir(stack_dir)):
        if fn.lower().endswith(".ets") and not fn.lower().startswith("blob"):
            out.append(os.path.join(stack_dir, fn))
    return out


def open_slide(vsi_path: str) -> Slide:
    """Parse a .vsi and pair each image stack with its .ets pixel file."""
    vsi_path = os.path.abspath(vsi_path)
    base = os.path.splitext(os.path.basename(vsi_path))[0]
    data_dir = os.path.join(os.path.dirname(vsi_path), f"_{base}_")
    meta = [m for m in parse_vsi(vsi_path) if m.width and m.pixel_size_um]
    if not os.path.isdir(data_dir):
        raise FileNotFoundError(f"missing data folder {data_dir}")
    stacks = []
    for sd in sorted(os.listdir(data_dir), key=natural_key):
        full = os.path.join(data_dir, sd)
        if not (sd.startswith("stack") and os.path.isdir(full)):
            continue
        for ets_path in _ets_candidates(full):
            ets = EtsFile(ets_path)
            stacks.append((sd, ets_path, ets))
    # match by tile geometry; ties are resolved by order of appearance
    regions: list[Region] = []
    used: set[int] = set()
    for sd, ets_path, ets in stacks:
        nx, ny = ets.grid[0]
        match = None
        for i, m in enumerate(meta):
            if i in used:
                continue
            if math.ceil(m.width / TILE) == nx and math.ceil(m.height / TILE) == ny:
                nch = len(m.channel_names) or (3 if ets.size_c_ets == 3 else 1)
                if nch == ets.n_channels or ets.size_c_ets == 3:
                    match = i
                    break
        if match is None:
            continue
        used.add(match)
        m: StackMeta = meta[match]
        if ets.size_c_ets == 3:
            kind, chans = "label", ["RGB"]
        elif m.name.lower().startswith("overview"):
            kind, chans = "overview", m.channel_names or ["Overview"]
        else:
            kind = "scan"
            chans = m.channel_names or [f"Ch{i + 1}" for i in range(ets.n_channels)]
        regions.append(Region(vsi_path, sd, ets_path, kind, m.name, m.width, m.height,
                              m.pixel_size_um, chans, _ets=ets))
    k = 0
    for r in regions:
        if r.kind == "scan":
            k += 1
            r.index = k
    return Slide(vsi_path, regions)


def list_vsi(folder: str) -> list[str]:
    """VSI files in a folder, naturally sorted (Image, Image_01, Image_02 ...)."""
    files = [f for f in os.listdir(folder) if f.lower().endswith(".vsi")]
    files.sort(key=lambda s: (s.lower() != "image.vsi", natural_key(s)))
    return [os.path.join(folder, f) for f in files]


def scan_folder(folder: str) -> list[Slide]:
    return [open_slide(p) for p in list_vsi(folder)]
