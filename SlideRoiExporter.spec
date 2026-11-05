# PyInstaller spec: one-folder build. Run:  python -m PyInstaller SlideRoiExporter.spec --noconfirm
a = Analysis(
    ["run_app.py"],
    pathex=["."],
    datas=[],
    hiddenimports=[],
    excludes=["PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
              "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.Qt3DCore", "PySide6.QtQuick",
              "PySide6.QtQml", "PySide6.QtMultimedia", "PySide6.QtCharts", "PySide6.QtDataVisualization",
              "tkinter", "matplotlib", "IPython", "pytest", "pandas.tests", "scipy.tests"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="SlideRoiExporter", console=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="SlideRoiExporter", upx=False)
