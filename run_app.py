"""Entry point for the packaged app (PyInstaller)."""
import multiprocessing

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from slide_roi.gui.main_window import main
    raise SystemExit(main())
