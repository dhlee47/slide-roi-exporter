import numpy as np

from slide_roi.render import auto_limits, merge_rgb, normalize, to_8bit


def test_auto_limits_ignores_empty_background():
    a = np.zeros((100, 100), np.uint16)
    a[40:60, 40:60] = np.arange(400, dtype=np.uint16).reshape(20, 20) + 1000
    lo, hi = auto_limits(a)
    assert lo >= 1000 and hi <= 1400 and hi > lo


def test_normalize_and_8bit():
    a = np.array([[0, 500, 1000, 2000]], np.uint16)
    assert normalize(a, 0, 1000).tolist() == [[0.0, 0.5, 1.0, 1.0]]
    assert to_8bit(a, 0, 1000).tolist() == [[0, 128, 255, 255]]


def test_merge_is_additive_and_clipped():
    a = np.full((2, 2), 1000, np.uint16)
    rgb = merge_rgb({"A": a, "B": a}, {"A": (0, 1000), "B": (0, 1000)},
                    {"A": (255, 0, 0), "B": (255, 255, 0)})
    assert rgb.shape == (2, 2, 3) and rgb.dtype == np.uint8
    assert tuple(rgb[0, 0]) == (255, 255, 0)        # red + yellow saturates to yellow
    half = merge_rgb({"A": a}, {"A": (0, 2000)}, {"A": (0, 0, 255)})
    assert tuple(half[0, 0]) == (0, 0, 128)
