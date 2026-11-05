import math
import os

import cv2
import numpy as np
import pytest

from slide_roi import geometry, refine
from slide_roi.project import Placement, Roi
from slide_roi.registration import rot_flip
from slide_roi.slide import open_slide

SAMPLE2 = os.environ.get("SROI_SAMPLE_DIR", "D:/sample_scans")
need = pytest.mark.skipif(not os.path.isdir(SAMPLE2), reason="sample missing")


def make_pair(theta, flip):
    """Reference image I and target T with T(A p + b) = I(p) (positions in um)."""
    r = open_slide(os.path.join(SAMPLE2, "Image_12.vsi")).scans[0]
    lvl = 4
    w, h = r.level_size(lvl)
    a = r.read(lvl, 0, 0, 0, w, h)
    P = r.um_per_px * 2 ** lvl
    A = rot_flip(theta, flip)
    corners = np.array([[0, 0], [w, 0], [0, h], [w, h]], float) * P
    b_um = tuple(400.0 - (corners @ A.T).min(0))             # keep the whole transformed image at positive positions
    size = tuple(int(v) for v in ((corners @ A.T + b_um).max(0) / P + 20))
    bi = A @ np.array([0.5, 0.5]) + np.array(b_um) / P - 0.5
    m = np.hstack([A, bi.reshape(2, 1)])
    t = cv2.warpAffine(a, m, size, flags=cv2.INTER_LINEAR)
    return a, t, P, (w, h), b_um


@need
@pytest.mark.parametrize("theta,flip", [(0.0, False), (20.0, False), (0.0, True), (-35.0, True)])
def test_recovers_injected_error(theta, flip):
    a, t, P, (w, h), b = make_pair(theta, flip)
    ref_reader, tgt_reader = refine.ArrayReader(a, P), refine.ArrayReader(t, P)
    roi = Roi("ROI1", 1200, 900, w * P * 0.45, h * P * 0.35, 0.0)
    pl = Placement(flip, theta, b[0], b[1])
    cx, cy, rot, fl = geometry.target_pose(roi, pl)
    ww, hh = refine.window_um(roi)
    ref_crop = ref_reader.crop(roi.cx_um, roi.cy_um, roi.rotation_deg, False, ww, hh)
    # the true placement scores very high; then pretend the global fit was off by a little
    truth = refine.refine_roi(ref_crop, tgt_reader, (cx, cy, rot, fl), ww, hh)
    assert truth.before > 0.5
    err = (130.0, -90.0, 2.5)
    res = refine.refine_roi(ref_crop, tgt_reader, (cx + err[0], cy + err[1], rot + err[2], fl), ww, hh)
    assert res.after > res.before + 0.1
    assert abs(res.dx_um + err[0]) < 15 and abs(res.dy_um + err[1]) < 15, res
    assert abs(res.drot_deg + err[2]) < 1.0, res


@need
def test_no_change_when_already_right():
    a, t, P, (w, h), b = make_pair(0.0, False)
    roi = Roi("ROI1", 1200, 900, w * P * 0.45, h * P * 0.35, 0.0)
    pl = Placement(False, 0.0, b[0], b[1])
    pose = geometry.target_pose(roi, pl)
    ww, hh = refine.window_um(roi)
    ref_crop = refine.ArrayReader(a, P).crop(roi.cx_um, roi.cy_um, 0.0, False, ww, hh)
    res = refine.refine_roi(ref_crop, refine.ArrayReader(t, P), pose, ww, hh)
    assert math.hypot(res.dx_um, res.dy_um) < 10 and abs(res.drot_deg) <= 1.0


def test_weak_match_warning():
    from slide_roi.gui.step_review import needs_review, weak_rois
    pl = Placement(False, 0.0, 0.0, 0.0)
    pl.confidence = 0.97
    pl.auto_local = {"ROI1": [0, 0, 0, -0.14, -0.14]}          # nothing found, poor match (like Image_13)
    assert weak_rois(pl) == ["ROI1"] and needs_review(pl)
    pl.auto_local = {"ROI1": [0, 0, 0, 0.20, 0.20]}            # already aligned, fine
    assert not needs_review(pl)
    pl.auto_local = {"ROI1": [300, 100, 1.0, 0.1, 0.45]}       # moved but still weak
    assert needs_review(pl)
    pl.accepted = True
    assert not needs_review(pl)
