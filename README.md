# Slide ROI Exporter

A Windows desktop app that batch-exports **matching, zoomed-in regions (ROIs)** from folders of Olympus VS200
slide scans (`.vsi` plus the `_ImageX_` folders). You draw the ROI once on a reference slide; the app finds the
same anatomical spot on every other slide and exports identical-size images for each channel, an optional merge,
and an overview with the ROI boxes. No Java, no GPU; made for 0.5 to 2 GB slides, 1 to 100 slides per folder.

All screenshots below show the **DAPI** channel only, from a folder of sagittal mouse brain sections.

| | |
|---|---|
| Reads | Olympus `.vsi` / `.ets` (own reader, JPEG2000 tiles, pyramid levels) |
| Writes | TIFF (8 or 16 bit), PNG, JPG: `G{Group}_S{Sample}_{Slide}_{Channel}_ROI{n}.tif` |
| Needs | Windows, Python 3.10+ (the `.bat` sets everything else up) |

## Demo: 20 slides, one ROI drawn

One hippocampus ROI was drawn on a single reference slide (DAPI). The app placed it on the other 20 slides of the
set, mirrored ones included, in about a minute and a half on a laptop (no GPU).

**Review screen.** Each card is one slide with its ROI box; the orange tags are slides the app asks you to look at.
Here it flagged 10 of 20, which is deliberately cautious.

![Review of 20 placed slides](docs/img/10_demo_review.png)

**Result: the same hippocampus ROI on every slide** (rows and columns are just the order of the slides):

![Exported hippocampus ROIs](docs/img/12_demo_rois.jpg)

**Result: whole-slide overviews**, each turned and mirrored into the reference orientation:

![Aligned overviews](docs/img/11_demo_overviews.jpg)

These were checked by eye. A few slides that sit at a different section depth, or have tissue folds or bright
artefacts, come out slightly shifted, which is what the amber flags are for.

## Start it

Double-click **`Slide ROI Exporter.bat`**. The first run creates a private `.venv` and installs the packages
(a few minutes, internet needed once); later runs start straight away. A scan folder dropped onto the `.bat`
opens directly. From a terminal: `python run_app.py [folder]`.

## The six steps

### 1. Slides
Choose the scan folder and untick any slide you don't want. Slides with several scan regions are listed separately.

![Slides](docs/img/1_slides.png)

### 2. Study sheet (optional)
Load a CSV with `Slide ID`, `Group ID` and `Sample ID` columns; the group and sample go into the file names.
Columns named `Ch_<name>` (e.g. `Ch_SpGreen`) rename channels. Without a sheet, files are named from the slide
and the channel names stored in the scan.

![Study sheet](docs/img/2_sheet.png)

### 3. Export options
Number of ROIs per slide, which channels, merge on/off, format, bit depth, contrast mode and output folder.
*Same brightness window for every slide* uses the display window you set on the reference slide, so images are
comparable across animals.

![Export options](docs/img/3_options.png)

### 4. Draw ROIs
Pick the reference slide, press **Draw ROI k of N**, and drag on the image. Move or resize with the mouse, or type
width and height in µm (the aspect ratio can be locked). Every slide gets the same output size and pixel density.
The channel panel has Black and White point sliders and a colour per channel.

![Draw ROIs](docs/img/4_draw_roi.png)

### 5. Review placements
**Run automatic placement** registers every slide to the reference (rotation and mirroring included), then
fine-tunes each ROI on its own. Cards are green when confident and amber when you should look, for example
low confidence or **ROI match weak**. The tag *tuned 321 µm* shows how far the per-ROI fine-tune moved the box.

![Review](docs/img/5_review.png)

Double-click a card to open the editor: drag or rotate the ROIs, tick *Mirrored*, untick *Move all ROIs together*
to adjust a single ROI, then **Mark as checked**.

![Editor](docs/img/6_editor.png)

### 6. Export
Runs in the background with a live elapsed and remaining time, and prints a runtime summary at the end.

![Export](docs/img/7_export.png)

## What you get

**ROI crops.** The same region on every slide, same size and orientation (DAPI, hippocampus, 6 slides):

![ROI crops](docs/img/8_roi_crops.jpg)

**Overviews.** Each whole-slide overview is turned and mirrored into the reference slide's orientation, on the
reference's canvas, so they line up and compare directly:

![Overviews](docs/img/9_overviews.jpg)

## How the matching works

1. **Whole-section registration.** A DAPI feature map (10 µm/px) is matched by FFT cross-correlation over both
   mirror states and 8° rotation steps at 40 µm/px, then refined by phase correlation to about 0.5° and a few µm.
   Scale is fixed (all slides share the scanner's pixel size). A confidence score (0 to 100%) combines the match
   score with its margin over the next-best orientation.
2. **Per-ROI fine-tune.** The reference ROI plus a margin is compared with the target at the predicted position,
   using band-passed nucleus-density maps (dense layers such as the granule cells matter more than single
   nuclei). An exhaustive search of up to 800 µm and 6° finds the best offset; it is applied only if it clearly
   improves the match.
3. **Review.** Low confidence, or a fine-tune that finds no convincing match, flags the slide for a manual look.

**Limits.** Placement is rigid (no stretching). Tested on one sagittal set; coronal sections and ROIs elsewhere in
the brain are unverified. A confident score can still be wrong (one slide in the sample set was), so check amber
cards and glance at the rest. CSV only, no `.xlsx`.

## Sessions

Projects save as `.sroi` (File, Save project). Progress is autosaved per folder in
`%APPDATA%\SlideRoiExporter\autosave`, and File, Recent projects reopens earlier work.

## Development

```
pip install -r requirements.txt
python -m pytest            # real-data tests are skipped if the sample folder is missing
python -m PyInstaller SlideRoiExporter.spec --noconfirm   # optional one-folder exe, about 400 MB
```

More detail: [USER_GUIDE.md](USER_GUIDE.md), [SPEC.md](SPEC.md).

Real-data tests read the folders named by the environment variables `SROI_SAMPLE_DIR` (a folder of `.vsi` scans) and
`SROI_SAMPLE1_DIR`; they are skipped when those folders are missing.
