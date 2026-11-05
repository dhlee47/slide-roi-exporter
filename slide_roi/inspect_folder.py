"""Command line check: python -m slide_roi.inspect_folder <folder> [--preview OUTDIR]"""
from __future__ import annotations

import os
import sys
import time

import cv2
import numpy as np

from .slide import scan_folder


def main(argv):
    folder = argv[1]
    outdir = argv[argv.index("--preview") + 1] if "--preview" in argv else None
    t0 = time.time()
    slides = scan_folder(folder)
    print(f"{len(slides)} slides parsed in {time.time() - t0:.1f}s")
    for s in slides:
        for r in s.scans:
            wum, hum = r.size_um
            print(f"{s.name:10s} R{r.index} {r.width}x{r.height}px  {wum/1000:.2f}x{hum/1000:.2f}mm  "
                  f"{r.um_per_px:.5f}um/px  levels={r.n_levels}  ch={r.channel_names}")
        if outdir:
            os.makedirs(outdir, exist_ok=True)
            for r in s.scans:
                t1 = time.time()
                p, lvl = r.preview(0, 1200)
                lo, hi = np.percentile(p[p > 0], [1, 99.5]) if (p > 0).any() else (0, 1)
                img = np.clip((p.astype(np.float32) - lo) / max(hi - lo, 1), 0, 1)
                cv2.imwrite(os.path.join(outdir, f"{s.name}_R{r.index}_ch0_L{lvl}.png"), (img * 255).astype(np.uint8))
                print(f"   preview L{lvl} {p.shape} in {time.time() - t1:.2f}s")


if __name__ == "__main__":
    main(sys.argv)
