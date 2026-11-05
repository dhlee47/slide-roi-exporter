import os
import threading
from types import SimpleNamespace

import numpy as np
import pytest
import tifffile

from slide_roi import geometry
from slide_roi.exporter import Job, export_all, planned_files
from slide_roi.project import ExportOptions, Roi
from slide_roi.slide import open_slide

PX = 0.5  # um per pixel of the fake slide


def fake_region(h=200, w=300):
    rng = np.random.default_rng(1)
    img = rng.integers(1, 60000, (h, w), dtype=np.uint16)

    class R(SimpleNamespace):
        def read(self, level, ch, x0, y0, ww, hh):
            return self.img[y0:y0 + hh, x0:x0 + ww].copy()
    ets = SimpleNamespace(dtype=np.uint16)
    return R(img=img, width=w, height=h, pixel_size_um=(PX, PX), ets=ets)


def crop(r, cx_px, cy_px, n, rot=0.0, flip=False):
    m = geometry.roi_matrix(cx_px * PX, cy_px * PX, n * PX, n * PX, rot, flip, PX, r.pixel_size_um)
    return geometry.extract(r, 0, m, n, n)


def test_unrotated_crop_is_exact():
    r = fake_region()
    out = crop(r, 100, 80, 40)                      # centre (100,80), 40 px -> x0=80, y0=60
    assert np.array_equal(out, r.img[60:100, 80:120])


def test_flip_and_quarter_turn_are_exact():
    r = fake_region()
    base = crop(r, 100, 80, 40)
    assert np.array_equal(crop(r, 100, 80, 40, flip=True), base[:, ::-1])
    assert np.array_equal(crop(r, 100, 80, 40, rot=90), np.rot90(base, 1))
    assert np.array_equal(crop(r, 100, 80, 40, rot=180), np.rot90(base, 2))


def test_outside_is_zero_and_fraction():
    r = fake_region()
    out = crop(r, 5, 5, 40)                          # hangs over the top-left corner
    assert out[:15, :].sum() == 0 and out[25:, 25:].min() > 0
    m = geometry.roi_matrix(5 * PX, 5 * PX, 40 * PX, 40 * PX, 0, False, PX, r.pixel_size_um)
    assert 0.2 < geometry.fraction_inside(r, m, 40, 40) < 0.4


def test_out_size_is_identical_regardless_of_slide():
    assert geometry.out_size_px(800, 800, 0.32484) == (2463, 2463)


SAMPLE2 = os.environ.get("SROI_SAMPLE_DIR", "D:/sample_scans")


@pytest.mark.skipif(not os.path.isdir(SAMPLE2), reason="sample missing")
def test_export_real_slide(tmp_path):
    s = open_slide(os.path.join(SAMPLE2, "Image_12.vsi"))
    r = s.scans[0]
    job = Job("Image_12", "Image_12", r, None, False)
    rois = [Roi("ROI1", 600, 400, 8000, 4500), Roi("ROI2", 300, 300, 6000, 3000, rotation_deg=30)]
    o = ExportOptions(overview=True, overview_width_px=800, fmt="tiff", bit_depth=16, contrast="auto")
    out = str(tmp_path / "x")
    res = export_all([job], rois, o, None, out, r.um_per_px, channels=["DAPI", "SpGreen"], workers=2)
    assert not res.errors, res.errors
    files = sorted(os.listdir(out))
    assert len(files) == len(planned_files([job], rois, o, None, out, ["DAPI", "SpGreen"])) == 9
    assert "Image_12_DAPI_ROI1.tif" in files and "Image_12_Merge_Overview.tif" in files
    d = tifffile.imread(os.path.join(out, "Image_12_DAPI_ROI1.tif"))
    w, h = geometry.out_size_px(600, 400, r.um_per_px)
    assert d.shape == (h, w) and d.dtype == np.uint16 and d.max() > 0
    mrg = tifffile.imread(os.path.join(out, "Image_12_Merge_ROI2.tif"))
    assert mrg.shape[2] == 3 and mrg.dtype == np.uint8
    with tifffile.TiffFile(os.path.join(out, "Image_12_DAPI_ROI1.tif")) as t:
        xr = t.pages[0].tags["XResolution"].value
        assert abs(1e4 / (xr[0] / xr[1]) - r.um_per_px) < 1e-3          # um/pixel survives in the tags
    # skip-existing leaves files alone
    res2 = export_all([job], rois, o, None, out, r.um_per_px, channels=["DAPI", "SpGreen"],
                      existing="skip", workers=2)
    assert not res2.written and len(res2.skipped) == 9


@pytest.mark.skipif(not os.path.isdir(SAMPLE2), reason="sample missing")
def test_png_jpg_and_cancel(tmp_path):
    r = open_slide(os.path.join(SAMPLE2, "Image_12.vsi")).scans[0]
    job = Job("Image_12", "Image_12", r, None, False)
    rois = [Roi("ROI1", 300, 300, 8000, 4500)]
    for fmt in ("png", "jpg"):
        o = ExportOptions(overview=False, fmt=fmt, bit_depth=8, contrast="auto")
        res = export_all([job], rois, o, None, str(tmp_path / fmt), r.um_per_px, channels=["DAPI"])
        assert not res.errors and len(res.written) == 2
    ev = threading.Event()
    ev.set()
    res = export_all([job], rois, ExportOptions(), None, str(tmp_path / "c"), r.um_per_px, cancel=ev)
    assert res.cancelled and not res.written


def test_target_pose_reproduces_the_reference_crop():
    """A placement maps ref->target; cropping the target at the derived pose must show the same picture."""
    import cv2
    from slide_roi.project import Placement
    from slide_roi.registration import rot_flip
    rng = np.random.default_rng(3)
    base = cv2.GaussianBlur(rng.random((400, 600)).astype(np.float32), (0, 0), 3)
    ref = fake_region(400, 600)
    ref.img = (base * 60000).astype(np.uint16)
    for theta, flip in ((0.0, False), (30.0, False), (-90.0, True), (125.0, True)):
        A = rot_flip(theta, flip)
        size = (900, 900)
        b = np.array([450.0, 450.0]) - A @ np.array([300.0, 200.0]) + np.array([20.0, -10.0])
        inv = np.linalg.inv(A)
        T = cv2.warpAffine(ref.img.astype(np.float32), np.hstack([inv, (-inv @ b).reshape(2, 1)]), size,
                           flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
        tgt = fake_region(900, 900)
        tgt.img = T.astype(np.uint16)
        b_edge = (b - (A - np.eye(2)) @ np.array([0.5, 0.5])) * PX
        pl = Placement(flip=flip, theta_deg=theta, bx_um=b_edge[0], by_um=b_edge[1])
        roi = Roi("ROI1", 80 * PX, 50 * PX, 250 * PX, 180 * PX, rotation_deg=17.0)
        w, h = geometry.out_size_px(roi.width_um, roi.height_um, PX)
        m_ref = geometry.roi_matrix(roi.cx_um, roi.cy_um, roi.width_um, roi.height_um, roi.rotation_deg,
                                    False, PX, ref.pixel_size_um)
        cx, cy, rot, fl = geometry.target_pose(roi, pl)
        m_tgt = geometry.roi_matrix(cx, cy, roi.width_um, roi.height_um, rot, fl, PX, tgt.pixel_size_um)
        a = geometry.extract(ref, 0, m_ref, w, h).astype(float)
        c = geometry.extract(tgt, 0, m_tgt, w, h).astype(float)
        a, c = a - a.mean(), c - c.mean()
        ncc = (a * c).sum() / np.sqrt((a * a).sum() * (c * c).sum())
        assert ncc > 0.97, (theta, flip, ncc)


def test_placement_edit_operations_keep_the_anchor_roi_fixed():
    from slide_roi.project import Placement
    roi = Roi("ROI1", 800, 600, 3000, 2000, rotation_deg=10.0)
    other = Roi("ROI2", 500, 500, 5000, 1000)
    pl = Placement(flip=False, theta_deg=20.0, bx_um=100.0, by_um=-50.0)
    c0 = geometry.target_pose(roi, pl)[:2]
    geometry.rotate_about(pl, roi, 15.0)
    assert np.allclose(geometry.target_pose(roi, pl)[:2], c0)
    assert abs(geometry.target_pose(roi, pl)[2] - (20.0 + 15.0 + 10.0)) < 1e-9
    geometry.set_flip(pl, roi, True)
    assert np.allclose(geometry.target_pose(roi, pl)[:2], c0)
    before = np.array(geometry.target_pose(other, pl)[:2])
    geometry.translate(pl, 30.0, -20.0)
    assert np.allclose(np.array(geometry.target_pose(other, pl)[:2]) - before, [30.0, -20.0])


def test_local_correction_adds_on_top_and_survives_edits():
    import math
    from slide_roi import geometry
    from slide_roi.project import Placement, Project, Roi
    roi = Roi("ROI1", 800, 600, 3000.0, 2000.0, 10.0)
    for flip in (False, True):
        pl = Placement(flip, 25.0, 1500.0, -400.0)
        g = geometry.target_pose(roi, pl)
        pl.local["ROI1"] = [60.0, -30.0, 3.0, 0.1, 0.7]
        c = geometry.target_pose(roi, pl)
        assert abs(c[0] - g[0] - 60) < 1e-9 and abs(c[1] - g[1] + 30) < 1e-9
        assert abs((c[2] - g[2] + 180) % 360 - 180 - 3.0) < 1e-9
        # editing the whole slide keeps this ROI where it was
        before = geometry.target_pose(roi, pl)
        geometry.rotate_about(pl, roi, 7.0)
        after = geometry.target_pose(roi, pl)
        assert math.hypot(after[0] - before[0], after[1] - before[1]) < 1e-6
        geometry.set_flip(pl, roi, not flip)
        after2 = geometry.target_pose(roi, pl)
        assert math.hypot(after2[0] - before[0], after2[1] - before[1]) < 1e-6
    # round trip through the project file
    pr = Project(rois=[roi], placements={"A": pl})
    back = Project.from_dict(pr.to_dict())
    assert back.placements["A"].local["ROI1"][0] == 60.0
    old = pr.to_dict()
    for p in old["placements"].values():
        p.pop("local"); p.pop("auto_local")
    assert Project.from_dict(old).placements["A"].local == {}            # files from before this feature still open


@pytest.mark.skipif(not os.path.isdir(SAMPLE2), reason="sample missing")
def test_overview_is_in_reference_frame(tmp_path):
    r = open_slide(os.path.join(SAMPLE2, "Image_12.vsi")).scans[0]
    from slide_roi.project import Placement
    pl = Placement(True, 30.0, 6000.0, -2000.0)                 # mirrored and turned relative to the reference
    job = Job("Image_12", "Image_12", r, None, False, pl, r.size_um)
    o = ExportOptions(overview=True, overview_width_px=600, fmt="png", bit_depth=8, contrast="auto", merge=False)
    res = export_all([job], [Roi("ROI1", 600, 400, 8000, 4500)], o, None, str(tmp_path), r.um_per_px,
                     channels=[r.channel_names[0]], workers=1)
    assert not res.errors
    import cv2
    im = cv2.imread([str(p) for p in tmp_path.iterdir() if "Overview" in p.name][0], -1)
    assert im.shape[1] == 600 and im.shape[0] == round(600 * r.size_um[1] / r.size_um[0])
