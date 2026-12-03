# VSI ROI Batch Exporter

**Draw a region of interest once. Get the same anatomical region, at the same size and
orientation, out of every slide in the folder.**

![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![GUI](https://img.shields.io/badge/GUI-PySide6-41cd52)
![Platform](https://img.shields.io/badge/platform-Windows-lightgrey)
![Tests](https://img.shields.io/badge/tests-28-brightgreen)
![Dependencies](https://img.shields.io/badge/no%20Java-no%20GPU-informational)

![The same hippocampal region exported from 20 slides](docs/img/12_demo_rois.jpg)

*One ROI drawn on one reference slide, placed automatically on 20 others — mirrored sections
included — in about 90 seconds on a laptop. Rows and columns are just slide order.*

[Who it's for](#who-its-for) · [Quick start](#quick-start) · [How it works](#how-it-works-step-by-step) ·
[How the matching works](#how-the-matching-works) · [How it was tested](#how-it-was-tested) ·
[Example data](#example-data) · [Limits](#limits-and-non-goals) · [For developers](#for-developers)

> **About the images on this page.** They are real slide scans — sagittal mouse brain sections,
> DAPI channel — because synthetic tissue cannot demonstrate whether anatomical registration
> works. They are shown unlabelled: no study, group, or treatment identity is attached to any
> slide, and none is needed to judge the alignment.

---

## Who it's for

Anyone who images a tray of slides on an Olympus VS200 and then needs the *same* region — a
hippocampus, a cortical layer, an injection site — out of all of them for comparison.

The manual version of this job is opening each 0.5–2 GB slide in the vendor's viewer, hunting
for the region by eye, drawing a box that is roughly the same size as last time, exporting each
channel, and repeating twenty to a hundred times. It takes an afternoon, and the boxes are
never quite the same size or quite in the same place, which is exactly the thing that makes the
resulting figure panel look wrong.

## What problem it solves

1. **Finding the same place on every section.** Sections land on the slide at arbitrary
   rotations, and about half the time mirrored. This registers each whole section to the
   reference — rotation and flip included — then fine-tunes each ROI individually against the
   local cell pattern.
2. **Identical output geometry.** Every exported crop has the same pixel dimensions and the
   same µm/pixel, so panels tile without rescaling and intensities stay comparable.
3. **Reading the format at all.** Olympus `.vsi`/`.ets` normally means Bio-Formats and a Java
   runtime. This has its own reader: it parses the ETS tile table and decodes the JPEG2000
   tiles through OpenCV, and only touches the tiles it needs.
4. **Knowing which ones to check.** Automatic placement that silently fails is worse than no
   automation. Every slide gets a confidence score and is flagged for review when the match is
   weak.

## Quick start

Double-click **`Slide ROI Exporter.bat`**. The first run creates a private `.venv` and installs
into it (a few minutes, internet needed once); later runs start straight away. Dropping a scan
folder onto the `.bat` opens it directly.

From a terminal:

```bash
pip install -r requirements.txt
python run_app.py [folder]
```

No Java, no GPU, no installation.

## How it works, step by step

### 1. Pick the slides

![The slide list](docs/img/1_slides.png)

Scanning reads only the `.vsi` and `.ets` **headers**, never the pixels, so a hundred slides
list in seconds. A slide holding more than one scan region is listed once per region, because
stack IDs in the file are arbitrary numbers and regions can differ in size.

### 2. Attach a study sheet (optional)

![The study sheet step](docs/img/2_sheet.png)

A CSV with `Slide ID`, `Group ID` and `Sample ID` feeds the output filenames. Columns named
`Ch_<name>` rename channels. `Image-01`, `Image_01`, `image_1` and `01` all resolve to the same
slide, because every sheet in the wild spells them differently. Unmatched rows and unmatched
slides are both flagged here rather than discovered later.

Skip it and files are named from the slide and the channel names stored in the scan.

### 3. Set the export options

![Export options](docs/img/3_options.png)

Number of ROIs per slide, which channels, merge on or off, TIFF/PNG/JPG, 8 or 16 bit, and the
contrast mode.

*Same brightness window for every slide* is the option that matters scientifically: it applies
the display window you set on the reference slide to all of them, so a difference in the output
is a difference in the tissue and not in the stretch. Per-image auto-contrast is available, and
is the wrong default for comparison work.

### 4. Draw the ROI

![Drawing an ROI on the reference slide](docs/img/4_draw_roi.png)

Pick a reference slide and drag a box, or type its width and height in µm with the aspect ratio
locked. Whatever you draw fixes the output size and pixel density for every slide in the run.

### 5. Review the placements

![The review screen, 20 slides placed](docs/img/5_review.png)

This is the screen the tool is really built around. Each card is one slide with its ROI box
drawn on the section. **Green means confident, amber means look at this one.** In the run
above it flagged 10 of 20 — deliberately cautious, because a missed bad placement costs more
than a glance at a good one.

The tag *tuned 321 µm* records how far the per-ROI fine-tune moved the box from where the
whole-section fit put it: a large number is not an error, but it is worth knowing about.
*ROI match weak* flags an ROI the fine-tune could not confidently place even when the
whole-section confidence was high.

![The placement editor](docs/img/6_editor.png)

Double-click any card to drag or rotate the ROIs, tick *Mirrored*, or untick *Move all ROIs
together* to nudge a single one. **Mark as checked** records that a human looked.

### 6. Export

![Export running](docs/img/7_export.png)

Runs in the background with live elapsed and remaining time and a runtime summary at the end.
Existing files can be overwritten or skipped.

## What you get

**The ROI crops** — the same region, same size, same orientation, on every slide:

![Six exported ROI crops](docs/img/8_roi_crops.jpg)

**The overviews** — each whole slide turned and mirrored into the reference slide's orientation
and placed on the reference's canvas, so the sections line up and can be compared directly:

![Aligned whole-slide overviews](docs/img/11_demo_overviews.jpg)

Files are named `G{Group}_S{Sample}_{Slide}_{Channel}_ROI{n}.tif`, with µm/pixel written into
the TIFF resolution tags so ImageJ shows the correct scale without being told.

## How the matching works

Three stages, each with its own failure mode made visible rather than hidden:

1. **Whole-section registration.** A DAPI feature map at 10 µm/px is matched by FFT
   cross-correlation over both mirror states and 8° rotation steps at 40 µm/px, then refined by
   phase correlation to roughly 0.5° and a few µm. Scale is held fixed — every slide came off
   the same scanner at the same pixel size, so allowing scale to float would only add a way to
   be wrong. Confidence combines the match score with its *margin over the next-best
   orientation*, which is what catches a near-symmetric section matching the wrong way round.
2. **Per-ROI fine-tune.** The reference ROI plus a margin is compared against the target at the
   predicted position using band-passed nucleus-density maps, so dense layers like the granule
   cells dominate and single nuclei do not. An exhaustive search over ±800 µm and ±6° finds the
   best offset, and it is applied **only if it clearly improves the match** — otherwise the
   whole-section position stands and the slide is flagged instead.
3. **Review.** Low confidence, or a fine-tune that found no convincing match, sends the slide
   to the review screen amber.

## How it was tested

**28 tests** across the reader, geometry, registration, refinement, rendering and project I/O.
The interesting ones do not check that the code runs — they check that it gets a *known answer*
back:

**Registration recovers motion it was never told about.** A reference section is warped by a
known rotation and flip (`37°`, `-90°`, `0°+flip`, `150°+flip`, `5°`) plus a translation, with
noise added, and the registration has to recover it:

- the mirror state must be exactly right,
- the angle within **1°**,
- the mapped centre within **25 µm**,
- confidence above **0.6**, in under **15 seconds**.

**Fine-tuning recovers an injected error.** A placement is deliberately knocked off by
130 µm, −90 µm and 2.5°; `refine_roi` has to pull it back to within **15 µm and 1°**, and must
report a better score than it started with. A separate test asserts it does **not** move a
placement that was already correct — the failure mode that would quietly destroy good
placements.

**Geometry is exact, not approximate.** Unrotated crops are checked to be bit-exact; flips and
quarter-turns are checked to be bit-exact; out-of-bounds regions are checked to be zero with
the correct in-bounds fraction reported; and output size is asserted identical regardless of
which slide it came from, which is the whole promise of the tool.

**The reader is checked against real slides.** Two scan regions inside one `.vsi`, full-
resolution reads matching expected shapes and content, and — the one most likely to be subtly
wrong — a coarse pyramid level matching the downsampled geometry of the full-resolution read.

```bash
python -m pytest                 # real-data tests skip when the sample folders are absent
```

Tests that need real slides read `SROI_SAMPLE_DIR` and `SROI_SAMPLE1_DIR` and skip when unset,
so the suite runs anywhere.

**What testing has not established, stated plainly:** the 20-slide run above was checked by
**eye**, not against ground-truth coordinates, because no ground truth exists for "the same
hippocampus". One slide in that set scored confident and was still wrong. That is the honest
accuracy claim, and it is why the review screen exists and why its flagging is tuned to be
over-cautious.

## Example data

The demo on this page is a real 21-slide set of sagittal mouse brain sections, DAPI channel,
scanned on a VS200 at 0.32484 µm/pixel. One hippocampal ROI was drawn on one slide; the other
20 were placed automatically.

Slides are shown by position only — no group, treatment or study identity is attached to any
image here, and the alignment result does not depend on any.

Sample `.vsi` files are not committed: they are 0.5–2 GB each. The real-data tests read their
location from `SROI_SAMPLE_DIR` / `SROI_SAMPLE1_DIR` and skip without them, so a fresh clone
runs the full synthetic suite with no data at all.

## Limits and non-goals

- **Placement is rigid.** Translation, rotation and flip, plus a small per-ROI nudge. A section
  that is stretched, torn or cut at a different depth will not be corrected, and should be
  caught at review.
- **A confident score can still be wrong.** One slide in the sample set was. Check the amber
  cards and glance at the rest.
- **Tested on one sagittal set.** Coronal sections, and ROIs elsewhere in the brain, are
  unverified.
- **Olympus only**, and **CSV only** — no `.xlsx`.
- **No analysis.** It exports images; it does not quantify them, stitch them, or handle
  Z-stacks or time series.
- Roughly 3 s per slide to place, and 3–6 s per slide per 1 mm ROI to export.

## For developers

```
slide_roi/vsi.py, ets.py     the Olympus reader: VSI tag tree, ETS tile table, JPEG2000 tiles
slide_roi/registration.py    whole-section FFT/phase-correlation matching
slide_roi/refine.py          per-ROI fine-tune on band-passed nucleus-density maps
slide_roi/geometry.py        ROI <-> slide coordinate maths, exact crops
slide_roi/render.py          contrast windows, channel colour, merge
slide_roi/exporter.py        TIFF/PNG/JPG writing, resolution tags
slide_roi/gui/               PySide6 six-step wizard
```

```bash
pip install -r requirements.txt
python -m pytest
python -m PyInstaller SlideRoiExporter.spec --noconfirm   # one-folder exe, about 400 MB
```

Projects save as `.sroi`; progress autosaves per folder under
`%APPDATA%\SlideRoiExporter\autosave`, and *File → Recent projects* reopens earlier work.

More detail: [USER_GUIDE.md](USER_GUIDE.md) for the task-oriented guide, [SPEC.md](SPEC.md) for
the format findings — the ETS header layout, tile table, pyramid structure and pixel-size
location were all established by inspecting real files, and that work is written down there.
