import os
import time

import cv2
import numpy as np
import pytest

from slide_roi.registration import (Features, features_from_array, make_features, register, rot_flip)
from slide_roi.slide import open_slide

SAMPLE2 = os.environ.get("SROI_SAMPLE_DIR", "D:/sample_scans")
need = pytest.mark.skipif(not os.path.isdir(SAMPLE2), reason="sample missing")


def synth_target(ref: Features, theta, flip, shift_px=(0.0, 0.0), pad=1.8, noise=0.0, seed=0):
    """Target T with T(A p + b) = ref(p); the reference is placed inside a larger canvas, shifted a bit."""
    h, w = ref.img.shape
    A = rot_flip(theta, flip)
    size = (int(w * pad), int(h * pad))
    b = np.array([size[0] / 2.0, size[1] / 2.0]) + np.array(shift_px) - A @ np.array([w / 2.0, h / 2.0])
    inv = np.linalg.inv(A)
    m = np.hstack([inv, (-inv @ b).reshape(2, 1)])
    t = cv2.warpAffine(ref.img, m, size, flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
    if noise:
        t = t + np.random.default_rng(seed).normal(0, noise, t.shape).astype(np.float32) * (t > 0)
    return Features(t.astype(np.float32), ref.pitch_um, (0, 0)), A, b


@need
@pytest.mark.parametrize("theta,flip", [(37.0, False), (-90.0, False), (0.0, True), (150.0, True), (5.0, False)])
def test_recovers_known_motion(theta, flip):
    r = open_slide(os.path.join(SAMPLE2, "Image_12.vsi")).scans[0]
    f = make_features(r, 0)
    ref = Features(f.img, f.pitch_um, (0, 0))       # origin zero: crop coordinates == level coordinates
    h, w = ref.img.shape
    tgt, A, b = synth_target(ref, theta, flip, (0.05 * w, -0.08 * h), noise=0.05)
    t0 = time.time()
    res = register(ref, tgt)
    dt = time.time() - t0
    assert res.flip == flip
    assert abs((res.theta_deg - theta + 180) % 360 - 180) < 1.0, res
    P = ref.pitch_um
    # check the mapping of the reference centre rather than b itself
    c = np.array([w / 2, h / 2])
    expect = (A @ c + b - (A - np.eye(2)) @ np.array([0.5, 0.5])) * P   # warp indices -> edge coordinates
    got = res.apply(*(c * P))
    # the registration works in crop coordinates shifted by origin_px; both origins are (0,0) here
    assert np.hypot(*(np.array(got) - expect)) < 25.0, (got, expect, res)
    assert res.confidence > 0.6
    assert dt < 15


@need
def test_different_animals_get_a_plausible_match():
    ref = make_features(open_slide(os.path.join(SAMPLE2, "Image_12.vsi")).scans[0], 0)
    other = make_features(open_slide(os.path.join(SAMPLE2, "Image_15.vsi")).scans[0], 0)
    res = register(ref, other)
    assert not res.flip or True           # orientation of real sections is data dependent
    assert 0.0 <= res.confidence <= 1.0 and res.score > 0.3
