from slide_roi.project import Placement, Project, Roi, load_project, save_project
from slide_roi.sheet import (channel_label, filename, load_sheet, match_slides, safe,
                             slide_key)

TSV = (
    "Slide ID\tSample ID\tGroup ID\tStrain\tDescription\tStain\tCh_SpOrange\n"
    "Image\t13\t1\thTfR x 5xFAD (NBI)\t3mo\tbAmyloid (555)\tbAmyloid\n"
    "Image-01\t25\t2\tCD98 x 5xFAD (NBI)\t3mo\tbAmyloid (555)\t\n"
    "Image-02\t16\t3\thTfR x 5xFAD (NBI)\t5mo\tbAmyloid (555)\tbAmyloid\n"
    "Image-09\t99\t4\tx\ty\tz\t\n"
)


def test_slide_key_variants():
    for n in ("Image-01", "Image_01", "image_1", "Image_01.vsi", "IMAGE 1"):
        assert slide_key(n) == ("image", 1)
    assert slide_key("Image") == slide_key("Image.vsi") == ("image", 0)
    assert slide_key("Image_23") == ("image", 23)
    assert slide_key("Image_10") != slide_key("Image_1")


def test_load_and_match(tmp_path):
    p = tmp_path / "s.csv"
    p.write_text("﻿" + TSV, encoding="utf-8")        # BOM + tab delimiter
    sh = load_sheet(str(p))
    assert sh.has_slide_id and len(sh.rows) == 4
    res = match_slides(["Image", "Image_01", "Image_02", "Image_03"], sh)
    st = {m.slide: m.status for m in res.matches}
    assert st == {"Image": "matched", "Image_01": "matched", "Image_02": "matched", "Image_03": "no row"}
    assert [r.get("Slide ID") for r in res.unmatched_rows] == ["Image-09"]
    # manual re-link of Image_03 to the Image-09 row
    res2 = match_slides(["Image_03"], sh, {"Image_03": 3})
    assert res2.matches[0].status == "manual" and res2.matches[0].row.get("Sample ID") == "99"


def test_missing_slide_id_column(tmp_path):
    p = tmp_path / "bad.csv"
    p.write_text("Name,Group\nA,1\n")
    try:
        load_sheet(str(p))
        assert False
    except ValueError as e:
        assert "Slide ID" in str(e)


def test_channel_labels_and_filenames(tmp_path):
    p = tmp_path / "s.csv"
    p.write_text(TSV, encoding="utf-8")
    sh = load_sheet(str(p))
    m = match_slides(["Image", "Image_01"], sh)
    row0, row1 = m.matches[0].row, m.matches[1].row
    assert channel_label("SpOrange", row0, sh) == "bAmyloid"      # mapped
    assert channel_label("SpOrange", row1, sh) == "SpOrange"      # blank cell: keep metadata name
    assert channel_label("DAPI", row0, sh) == "DAPI"              # no column: keep
    assert channel_label("SpOrange", None, None) == "SpOrange"    # no sheet at all
    assert filename("Image_02", row0, "DAPI", "tif", roi=1) == "G1_S13_Image_02_DAPI_ROI1.tif"
    assert filename("Image_23", None, "Merge", ".png", roi=2, region=2) == "Image_23_R2_Merge_ROI2.png"
    assert filename("Image", row1, "DAPI", "tif") == "G2_S25_Image_DAPI_Overview.tif"
    assert safe('a/b:c d') == "a_b_c_d"


def test_project_roundtrip(tmp_path):
    pr = Project(folder=str(tmp_path), selected=["Image", "Image_23#2"], reference="Image_03")
    pr.options.fmt = "png"
    pr.options.colors["DAPI"] = (1, 2, 3)
    pr.rois = [Roi("ROI1", 800, 800, 5000, 4000)]
    pr.placements = {"Image": Placement(flip=True, theta_deg=12.5, bx_um=10.0, confidence=0.8, accepted=True)}
    f = tmp_path / "x.sroi"
    save_project(pr, str(f))
    back = load_project(str(f))
    assert back == pr
    assert back.missing_paths() == []
    pr.folder = str(tmp_path / "gone")
    assert pr.missing_paths() == [pr.folder]
