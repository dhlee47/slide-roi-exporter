import multiprocessing

from .gui.main_window import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
