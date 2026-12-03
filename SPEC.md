# Slide ROI Exporter: Specification (v0.1 draft)

Desktop app (Windows 11) that batch-exports consistent, zoomed ROI images (plus an optional overview) from a folder of Olympus VS200 `.vsi`/`.ets` slide scans, one file per channel plus a merge, with ROIs drawn once and auto-placed on all other slides.

## 1. Goals and non-goals

**Goals**
- Select a scan folder and a subset of slides.
- Link slides to a study CSV for naming and labelling.
- Draw ROIs once on a reference slide; auto-place matching ROIs on the others (translation, rotation, flip; fixed scale), with a review screen and manual fix.
- Export each ROI (and an optional overview) per channel plus a merge, at identical physical size and µm/pixel across slides.
- Remember sessions. Usable by non-programmers (single `.exe`, no Java, no GPU).

**Non-goals (v1)**
- Image analysis or quantification, stitching, Z-stacks/time series, and non-Olympus formats.
- Reproducible-export metadata (explicitly not required). We do still write µm/pixel into TIFF resolution tags so ImageJ shows correct scale.

## 2. Findings from the sample data (verified)

Two sample sets were inspected: a single-slide test case, `Image_23.vsi` (VS200, 3 stacks plus label), and a 21-slide scan folder (`Image` through `Image_20`).

| Item | Finding |
|---|---|
| Container | `ImageX.vsi` (metadata, about 1.2 MB) and `_ImageX_/stackNNNNN/frame_t*.ets` (pixel tiles) |
| ETS header | `SIS\0` header, then `ETS\0` block: pixel type (4 = uint16, 2 = uint8), compression (3 = JPEG2000, 2 = JPEG), tile size 512×512 |
| Tile table | At `usedChunkOffset`: records of `(x, y, channel, level)` coordinates, file offset, byte length. Only tiles with tissue are stored (sparse) |
| Pyramid | Last coordinate is the level; each level is 2× smaller (verified from tile counts) |
| Decoding | JPEG2000 tiles decode with the already-installed OpenCV (OpenJPEG) as uint16 |
| Stack roles | `stack1` is the RGB label/macro image (8-bit). `stack10000` is the 1-channel Overview (60×31 tiles, same on all slides). `stack10004` (and `stack10007`) are the 20× multichannel scans |
| Multiple regions | A VSI can hold more than one 20× scan region (`Image_23` has two, of different size). Stack IDs are arbitrary numbers, so identify stacks by metadata and channel count, not by folder name |
| Scan size | Varies per slide (about 55×80 to 103×58 tiles). Some are portrait |
| Channels | Names are in the VSI metadata: `DAPI, SpGreen, SpOrange, Cy5.5, SpRed` (5 channels) in the large folder; `DAPI, SpGreen, SpOrange, Cy5.5` (4) in `Image_23` |
| Pixel size | 0.32484 µm/px (X and Y), a 16-byte double pair in the VSI tag area. Found in all 7 files checked |
| File names | Files are `Image`, `Image_01` ... `Image_20` (zero-padded). The sample CSV uses `Image-01` |

**Known gap:** the pixel-size value was located by scanning bytes. The VSI tag tree must be parsed properly (milestone M1) to tie each pixel size, channel list and protocol name to the right stack. If any file has a different scale between regions, the proper parse is what keeps ROI physical sizes correct. The Overview stack probably has its own pixel size.

## 3. User workflow (screens)

Layout follows the **wizard** with the **placement review** as its penultimate step. A step bar is always visible, with Back/Next and a persistent project name in the title.

### Step 1: Folder and slide selection
- Folder picker. The app scans for `Image*.vsi` and lists one row per **scan region** (e.g. `Image_23 · region 1`). Columns: checkbox, name, size (mm × mm), channels, CSV match status.
- Buttons: Select all, None, Invert, filter box. Optional "select by group" once the CSV is loaded.
- Scanning reads only the VSI and ETS headers, so 100 slides take seconds.

### Step 2: Study sheet
- Pick a CSV (also `.xlsx` if simple). Show a table preview with each row linked to its matched slide.
- Matching: normalise `Image`, `Image-01`, `Image_01`, `image_1` to a canonical key (prefix + integer). Rows with no slide, and slides with no row, are flagged in red. A manual re-link dropdown is available.
- Sheet is optional. Without it, names fall back to the slide ID only.
- Required column: `Slide ID`. Used in names if present: `Group ID`, `Sample ID`. Other columns are shown but unused.
- Optional channel mapping: columns named `Ch_<metadata name>` (e.g. `Ch_SpOrange` = `bAmyloid`) rename that channel in exported filenames for that slide. With no match, the metadata name (`DAPI`, `SpGreen`, `SpOrange`, `Cy5.5`, `SpRed`) is used unchanged.

### Step 3: Export options
- **Views per slide:** overview on/off, number of ROIs N (default 1; a full-ROI default means a single ROI covering the whole scan region).
- **Channels:** check boxes for each channel found plus Merge (all on by default).
- **Format:** TIFF / PNG / JPG; bit depth 16-bit (raw, TIFF/PNG) or 8-bit (JPG always 8-bit).
- **Contrast** (applies to 8-bit and merge only): (a) fixed per-channel min/max set once on the reference slide, applied to all; (b) auto per image (percentile stretch, default 0.1–99.9%).
- **Merge colours:** per-channel colour pickers. Defaults: DAPI blue, SpGreen green, SpOrange orange, SpRed red, Cy5.5 magenta.
- **Overview width** in pixels (e.g. 2000). ROI boxes are drawn on the overview.
- **Output folder:** default `<parent>/export_<date>`.
- Defaults when the user chooses "entire ROI": whole scan region, constant µm/pixel and constant output size (see 5.4).

### Step 4: Draw ROIs (reference slide)
- Shows a low-res preview (coarse pyramid level of the multichannel stack, DAPI or merge, selectable channel toggles). Pan, zoom, brightness sliders.
- Draw a rectangle for each ROI. Edit width/height in µm and see output pixels (µm ÷ 0.32484). Aspect ratio is locked while dragging by default (toggle).
- ROI list on the right: add, delete, rename, reorder. Reference slide can be changed (a dropdown) without losing ROIs.

### Step 5: Review placements (screen C)
- Reference thumbnail plus a grid of thumbnails, one per selected slide, each showing its proposed ROI box (rotated rectangle) and a confidence badge (green/amber/red). Filter: All, Needs review.
- Click a thumbnail to open a larger editor: drag to translate, a handle to rotate, a flip toggle, nudge keys, "reset to auto". Edited slides are marked Accepted.
- Low-confidence slides (below a threshold, default 0.35, adjustable) are listed first and cannot be hidden. The user may export anyway, with a warning.
- Per-ROI view: step through ROI 1, ROI 2, ... across all slides.

### Step 6: Export
- Progress bar, per-file log, Cancel (keeps what was written), Resume (skips existing files), and an "Open output folder" button.

## 4. Session / project file
- A JSON project file (`.sroi`) saved automatically next to the output folder and via File menu: folder, CSV path, selection, options, reference slide, ROI definitions, per-slide transforms and Accepted flags.
- "Recent projects" on launch. If a referenced file has moved, prompt to relocate.

## 5. Technical design

### 5.1 Stack
Python 3.12 (3.14 is installed here, but pin 3.12 for PyInstaller and wheel availability, to be confirmed in M0), PySide6 (GUI), numpy, opencv-python (J2K decode, warping, registration), scipy, tifffile (TIFF write with resolution tags), pandas (CSV), PyInstaller (single-folder `.exe`).

### 5.2 Modules
- `vsi_reader`: parse VSI tag tree (stacks, channel names, pixel sizes, protocol); `ets_reader`: tile table and tile decode; `Pyramid.read_region(level, x, y, w, h, channel)` assembling tiles, zero-filling missing tiles; LRU tile cache.
- `sheet`: CSV load, key normalisation, matching, channel mapping.
- `preview`: coarse-level DAPI/multichannel images (cached to disk as small PNG/NPY per slide, keyed by file mtime).
- `registration`: see 5.3.
- `roi`: ROI model (centre, width/height in µm, rotation, flip) in each slide's physical (µm) coordinates.
- `exporter`: crop, contrast, merge, naming, writing (worker pool).
- `project`: session JSON. `gui`: wizard and editors.

### 5.3 Auto-placement (registration)
Inputs: reference slide preview (DAPI by default, user can choose) and each target's preview, at about 10 µm/px (pyramid level about 5), tissue-masked and intensity-normalised.
1. For each target: for flip in {none, horizontal} and rotation in a coarse sweep (e.g. 10° steps over 360°): rotate (with scale fixed at 1), compute FFT phase correlation (Hann windowed) against the reference. Keep the peak response and shift.
2. Take the best 2–3 candidates; refine rotation to about 1° and shift to sub-pixel, then re-score.
3. Confidence = peak sharpness (peak vs. next-peak/background) normalised to 0–1. The transform (flip, rotation, translation) maps reference µm coordinates to target µm coordinates, so each ROI follows.
4. Optional per-ROI local refinement: re-run a small translation-only correlation in a window around each ROI, since sections deform slightly between animals.
5. If the DAPI channel is too weak (low contrast score), fall back to another channel or the sum of channels.
Sagittal vs coronal sections will often score low and be flagged for manual placement, which is the intended behaviour.
No CNN or GPU is needed. Target: under 5 s per slide on the Core Ultra 7 165H.

### 5.4 Export
- ROI physical size W×H µm → output pixels = size ÷ 0.32484, rounded once and identical for every slide (ROIs on slides with a different pixel size are resampled to the reference µm/pixel).
- For each slide and ROI: compute the inverse affine from output pixels to full-resolution source pixels; read only the needed L0 tiles; `cv2.warpAffine` (Lanczos/cubic) on uint16. Flipped or rotated slides are warped so the export is in the reference orientation.
- Memory: only the ROI's tiles are loaded (a 2000×2000 px export is well under 100 MB). Full slides are never loaded.
- Overview: whole scan region from a coarse level, resized to the chosen pixel width, with ROI boxes drawn in a distinct colour per ROI (burned in, saved as a separate file; the unannotated overview is also saved if requested).
- Merge: normalised channels × colour, summed with clipping, written as 8-bit RGB.
- Parallelism: process pool with 3–4 workers (J2K decode is CPU-bound); the GUI stays responsive.

### 5.5 Naming
`<ExportFolder>/<SlideID>/...` is **not** used; files go in one flat folder for easy import.
Pattern: `G{GroupID}_S{SampleID}_{SlideID}_{Channel}_ROI{n}.{ext}`, e.g. `G3_S16_Image_02_DAPI_ROI1.tif`, `..._Merge_ROI1.tif`, `..._Overview.tif`.
- Missing sheet fields are skipped (no empty `G_`).
- Channel part is the CSV mapping if present, else the metadata name.
- Slides with multiple regions append `_R{n}`.
- Illegal characters are replaced with `_`.

## 6. Performance and robustness
- Listing and header scan: seconds for 100 slides. Preview generation: under 3 s per slide, cached.
- Handles 0.5–2 GB slides (and the 53k×30k px class seen here) on 16 GB RAM.
- Corrupt or missing tiles: log a warning and continue; the export is marked "incomplete" in the log.
- Never overwrites silently: asks to overwrite, skip, or add a suffix.

## 7. Milestones
- **M0**: Environment check (Python version, PySide6, PyInstaller smoke test).
- **M1**: Reader: proper VSI tag parser; list regions, channels, pixel sizes; read arbitrary L0/level regions; unit tests against both sample folders.
- **M2**: CSV matching + session file.
- **M3**: GUI shell: steps 1–3, preview viewer.
- **M4**: ROI drawing and manual export (no auto-placement): the first usable version.
- **M5**: Registration and review screen.
- **M6**: Packaging, user guide, test with other lab members' data.

## 8. Open items and assumptions
1. Proper VSI tag parse may reveal different pixel sizes per stack; the app will always use the pixel size of the stack being read.
2. How to tell the 20× scan stacks from the Overview and label stacks in every file: assumed by channel count, bit depth and metadata name ("Overview"). Needs checking on more files (different objectives, brightfield scans).
3. Scale bars: not decided; assumed off by default and added in a later version if wanted.
4. Defaults for orange and Cy5.5 merge colours are my choice; user can change them.
5. Registration threshold (0.35) is a placeholder, to be tuned on real slides.
6. `.xlsx` sheets are secondary; CSV is the supported format.
7. The Overview stack is assumed identical across slides in a folder (as seen) and is not used for ROI placement.
