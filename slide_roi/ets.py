"""Reader for Olympus .ets tile files (SIS/ETS containers)."""
from __future__ import annotations

import struct
from collections import OrderedDict

import cv2
import numpy as np

TILE = 512
_REC = np.dtype([("u", "<u4"), ("c", "<u4", 4), ("off", "<u8"), ("n", "<u4"), ("u2", "<u4")])


class EtsFile:
    """One .ets file: a tile table plus on-demand tile decoding."""

    def __init__(self, path: str):
        self.path = path
        with open(path, "rb") as f:
            head = f.read(64)
            sig, hs, ver, nd, addoff, addsz, _, used_off, n_used, _ = struct.unpack("<4sIIIQIIQII", head[:48])
            if sig != b"SIS\0" or nd != 4:
                raise ValueError(f"{path}: unsupported ETS header")
            f.seek(addoff)
            a = f.read(addsz)
            e = struct.unpack("<4sIIIIIIIII", a[:40])
            self.pixel_type = e[2]        # 2 = uint8, 4 = uint16
            self.size_c_ets = e[3]        # 3 for the RGB label image, else 1
            self.compression = e[5]       # 2 = JPEG, 3 = JPEG2000
            self.tile_w, self.tile_h = e[7], e[8]
            f.seek(used_off)
            table = np.fromfile(f, dtype=_REC, count=n_used)
        if (self.tile_w, self.tile_h) != (TILE, TILE):
            raise ValueError(f"{path}: unexpected tile size {self.tile_w}x{self.tile_h}")
        x, y, c, lvl = (table["c"][:, i].astype(np.int64) for i in range(4))
        self.n_levels = int(lvl.max()) + 1
        self.n_channels = int(c.max()) + 1
        self.grid = []  # per level: (nx, ny)
        self._off = []
        self._len = []
        for L in range(self.n_levels):
            m = lvl == L
            nx, ny = int(x[m].max()) + 1, int(y[m].max()) + 1
            self.grid.append((nx, ny))
            off = np.full((self.n_channels, ny, nx), -1, np.int64)
            ln = np.zeros((self.n_channels, ny, nx), np.int64)
            off[c[m], y[m], x[m]] = table["off"][m].astype(np.int64)
            ln[c[m], y[m], x[m]] = table["n"][m].astype(np.int64)
            self._off.append(off)
            self._len.append(ln)
        self.dtype = np.uint16 if self.pixel_type == 4 else np.uint8
        self.n_tiles = n_used
        self._fh = None
        self._cache: OrderedDict = OrderedDict()

    def close(self):
        if self._fh:
            self._fh.close()
            self._fh = None

    def tile(self, level: int, channel: int, tx: int, ty: int):
        """Decoded tile, or None if it was never stored (empty background)."""
        nx, ny = self.grid[level]
        if not (0 <= tx < nx and 0 <= ty < ny):
            return None
        off = self._off[level][channel, ty, tx]
        if off < 0:
            return None
        key = (level, channel, tx, ty)
        t = self._cache.get(key)
        if t is not None:
            self._cache.move_to_end(key)
            return t
        if self._fh is None:
            self._fh = open(self.path, "rb")
        self._fh.seek(int(off))
        buf = self._fh.read(int(self._len[level][channel, ty, tx]))
        t = cv2.imdecode(np.frombuffer(buf, np.uint8), cv2.IMREAD_UNCHANGED)
        if t is None:
            raise IOError(f"{self.path}: tile {key} failed to decode")
        self._cache[key] = t
        if len(self._cache) > 256:
            self._cache.popitem(last=False)
        return t

    def read(self, level: int, channel: int, x0: int, y0: int, w: int, h: int) -> np.ndarray:
        """Pixels of a rectangle in level coordinates (missing tiles read as 0)."""
        shape = (h, w, 3) if self.size_c_ets == 3 else (h, w)
        out = np.zeros(shape, self.dtype)
        tx0, ty0 = max(x0, 0) // TILE, max(y0, 0) // TILE
        tx1, ty1 = (x0 + w - 1) // TILE, (y0 + h - 1) // TILE
        for ty in range(ty0, ty1 + 1):
            for tx in range(tx0, tx1 + 1):
                t = self.tile(level, channel, tx, ty)
                if t is None:
                    continue
                gx, gy = tx * TILE, ty * TILE
                sx0, sy0 = max(x0, gx), max(y0, gy)
                sx1, sy1 = min(x0 + w, gx + TILE), min(y0 + h, gy + TILE)
                if sx1 <= sx0 or sy1 <= sy0:
                    continue
                out[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0] = t[sy0 - gy:sy1 - gy, sx0 - gx:sx1 - gx]
        return out
