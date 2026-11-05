"""Reader tests against the two local sample sets (skipped if they are absent)."""
import os

import numpy as np
import pytest

from slide_roi.slide import natural_key, open_slide, scan_folder

SAMPLE1 = os.environ.get("SROI_SAMPLE1_DIR", "D:/sample_scans_1")
SAMPLE2 = os.environ.get("SROI_SAMPLE_DIR", "D:/sample_scans")

need1 = pytest.mark.skipif(not os.path.isdir(SAMPLE1), reason="sample 1 missing")
need2 = pytest.mark.skipif(not os.path.isdir(SAMPLE2), reason="sample 2 missing")


@need1
def test_two_regions_in_one_slide():
    s = open_slide(os.path.join(SAMPLE1, "Image_23.vsi"))
    assert [r.kind for r in s.regions].count("scan") == 2
    r1, r2 = s.scans
    assert (r1.width, r1.height) == (18617, 14440)
    assert (r2.width, r2.height) == (20003, 14900)
    assert r1.channel_names == ["DAPI", "SpGreen", "SpOrange", "Cy5.5"]
    assert abs(r1.um_per_px - 0.32484) < 1e-4


@need2
def test_folder_scan_and_naming_order():
    slides = scan_folder(SAMPLE2)
    assert len(slides) == 21
    assert [s.name for s in slides][:3] == ["Image", "Image_01", "Image_02"]
    for s in slides:
        assert len(s.scans) == 1
        assert s.scans[0].channel_names[0] == "DAPI" and s.scans[0].n_channels == 5


@need2
def test_full_res_read_shapes_and_content():
    s = open_slide(os.path.join(SAMPLE2, "Image_12.vsi"))
    r = s.scans[0]
    crop = r.read(0, 0, 20000, 12000, 1500, 1200)
    assert crop.shape == (1200, 1500) and crop.dtype == np.uint16
    assert crop.max() > 0
    # a rectangle straddling tile borders equals the concatenation of two reads
    a = r.read(0, 1, 20400, 12000, 300, 300)
    b = r.read(0, 1, 20400, 12000, 150, 300)
    c = r.read(0, 1, 20550, 12000, 150, 300)
    assert np.array_equal(a, np.hstack([b, c]))
    # outside the image reads as zeros without error
    assert r.read(0, 0, -100, -100, 50, 50).sum() == 0


@need2
def test_coarse_level_matches_downsampled_geometry():
    r = open_slide(os.path.join(SAMPLE2, "Image_12.vsi")).scans[0]
    p, lvl = r.preview(0, 1200)
    assert max(p.shape) <= 1200 and p.shape[1] == r.level_size(lvl)[0]


def test_natural_key():
    names = ["Image_10.vsi", "Image_2.vsi", "Image_01.vsi"]
    assert sorted(names, key=natural_key) == ["Image_01.vsi", "Image_2.vsi", "Image_10.vsi"]
