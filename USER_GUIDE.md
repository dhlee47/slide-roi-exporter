# Slide ROI Exporter: user guide

Exports matching zoomed-in regions (ROIs) from a folder of Olympus VS200 slide scans
(`.vsi` files plus their `_ImageX_` folders) as TIFF, PNG or JPG images.

## Starting
Double-click `Slide ROI Exporter.bat` (needs Python 3.10+ installed; the first run sets itself up in a `.venv`
folder and needs internet once). Or run `SlideRoiExporter.exe` (inside the `SlideRoiExporter` folder, keep the `_internal` folder next to it).
No installation, Java or GPU is needed. From source: `python run_app.py [folder]`.

## The six steps
1. **Slides**: choose the scan folder. Untick any slide you don't want. Several scan regions in one slide are listed separately.
2. **Study sheet** (optional): load a CSV with a `Slide ID` column, plus `Group ID` and `Sample ID`.
   Columns named `Ch_<metadata name>` (e.g. `Ch_SpGreen`) rename channels. Unmatched slides are flagged.
   Without a sheet, files are named from the slide and the metadata channel names (DAPI, SpGreen, …).
3. **Export options**: number of ROIs, channels (plus merge), format, 8 or 16 bit, contrast mode, overview, output folder
   (default: `export` inside the scan folder).
4. **Draw ROIs**: pick a reference slide, press *Draw ROI* (it counts "ROI 2 of 3" from step 3) and drag on the image.
   Each channel has Black and White point sliders (the display window) and a colour; they apply to every slide's 8-bit
   and merged output. Move or resize with the mouse,
   or type width/height in µm. Every slide gets the same output size and pixel density.
5. **Review placements**: the app registers every slide to the reference (rotation and mirroring included).
   After the whole-section match, each ROI is fine-tuned by comparing the cell pattern around it (untick
   *Fine-tune each ROI* to skip this; *Re-tune ROIs* redoes only that part). A slide card shows
   "tuned 140 µm" when the nudge was applied.
   Green is confident, amber needs a look. A card also turns amber with "ROI match weak" when the fine-tune
   could not find a convincing match for an ROI, even if the whole-section confidence is high. Double-click a slide to drag all its ROIs, rotate them or tick *Mirrored*;
   untick *Move all ROIs together* to adjust just the selected ROI. Press *Mark as checked* when it is right.
6. **Export**: runs in the background with a live elapsed/remaining time and a runtime summary at the end.
   Existing files can be overwritten or skipped.

## File names
`G{Group}_S{Sample}_{Slide}[_R{n}]_{Channel}_ROI{n}.tif`, and `…_{Channel}_Overview.tif` for the overview with ROI boxes. Every overview is turned and mirrored into the
reference slide's orientation (using the placement from step 5) and has the reference's frame and size.

## Sessions
Projects save as `.sroi` (File → Save project). Progress is also autosaved per folder in
`%APPDATA%\SlideRoiExporter\autosave`, and File → Recent projects reopens earlier work.

## Tips and limits
- Placement is rigid, plus a small per-ROI nudge (up to 800 µm and 6°). The nudge is only applied when it clearly
  improves the match, so a slide whose card shows no "tuned" tag kept the whole-section position. If a section is
  stretched or cut at a different level, check amber slides by hand.
- Moving or resizing a reference ROI discards its fine-tuning; press *Re-tune ROIs* afterwards.
- Changing the reference slide clears the placements.
- Budget about 3 s per slide for placement, and roughly 3 to 6 s per slide per 1 mm ROI to export.
- CSV only (no `.xlsx`).

## Building the exe
```
pip install -r requirements.txt pyinstaller
python -m PyInstaller SlideRoiExporter.spec --noconfirm
```
The result is `dist\SlideRoiExporter\` (about 400 MB, zip it to share).
