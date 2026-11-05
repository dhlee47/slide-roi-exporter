"""Minimal parser for the Olympus .vsi tag tree.

Only what the app needs is extracted: for every image volume (stack) the pixel
size, name, pixel bounds and channel names.  Stacks are later matched to their
ETS pixel files by geometry (see slide.py).
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

TAG_STACK = 2001          # volume that starts one image/stack
TAG_PIXEL_SIZE = 2019     # pair of doubles: um/px X, Y
TAG_NAME = 2030           # stack name string
TAG_BOUNDS = 2053         # 4 x int32: x0, y0, width, height (level 0 px)
TAG_CHANNEL_NAME = 2021   # string, one per channel, in channel order

T_STRING = (0x2000, 0x2002)


@dataclass
class StackMeta:
    offset: int
    name: str = ""
    pixel_size_um: tuple[float, float] | None = None
    width: int | None = None
    height: int | None = None
    channel_names: list[str] = field(default_factory=list)


def _walk(d: bytes):
    """Return every tag record as (offset, field_type, tag, size, data|None)."""
    seen: dict[int, tuple] = {}

    def vol(base: int) -> None:
        if base + 12 > len(d):
            return
        header_size = struct.unpack_from("<H", d, base)[0]
        p = base + header_size
        guard = 0
        while p + 16 <= len(d) and guard < 200000:
            guard += 1
            ft, tag, nxt, sz = struct.unpack_from("<IiII", d, p)
            rtype = ft & 0xFFFFFF
            extended = (ft >> 28) & 1
            inline = (ft >> 30) & 1
            extra = (ft >> 27) & 1
            is_vol = bool(extended and rtype in (0, 1) and not (rtype == 0 and sz < 24))
            if p not in seen:
                if is_vol:
                    seen[p] = (p, ft, tag, sz, None)
                    vol(p + 16 + (4 if extra else 0))
                else:
                    data = struct.pack("<I", sz) if inline else d[p + 16:p + 16 + sz]
                    seen[p] = (p, ft, tag, sz, data)
            if nxt == 0:
                break
            p = base + nxt

    vol(8)
    return [seen[k] for k in sorted(seen)]


def parse_vsi(path: str) -> list[StackMeta]:
    with open(path, "rb") as f:
        d = f.read()
    if d[:2] != b"II":
        raise ValueError(f"{path}: not a VSI file")
    stacks: list[StackMeta] = []
    cur: StackMeta | None = None
    for off, ft, tag, sz, data in _walk(d):
        rtype = ft & 0xFFFFFF
        if data is None:                      # a volume record
            if tag == TAG_STACK:
                cur = StackMeta(offset=off)
                stacks.append(cur)
            continue
        if cur is None:
            continue
        if tag == TAG_PIXEL_SIZE and cur.pixel_size_um is None and sz == 16:
            cur.pixel_size_um = struct.unpack("<2d", data)
        elif tag == TAG_NAME and rtype in T_STRING and not cur.name:
            cur.name = data.decode("utf-16le", "replace")
        elif tag == TAG_BOUNDS and sz == 16 and cur.width is None:
            _, _, w, h = struct.unpack("<4i", data)
            cur.width, cur.height = w, h
        elif tag == TAG_CHANNEL_NAME and rtype in T_STRING:
            cur.channel_names.append(data.decode("utf-16le", "replace"))
    return stacks
