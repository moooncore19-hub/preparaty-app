#!/usr/bin/env python3
"""Препарати — розпізнавання патоморфологічних препаратів на екрані."""
import sys


def selftest() -> int:
    """Перевірка зібраного застосунку без вікна (використовується під час збірки)."""
    import cv2
    import numpy as np
    from PySide6 import QtWidgets  # noqa: F401
    from prepscan import ui  # noqa: F401
    from prepscan.db import Database
    from prepscan.matcher import Matcher
    from prepscan.paths import bundled_data_dir
    from prepscan.version import __version__
    import os

    db = Database(bundled_data_dir())
    m = Matcher()
    bundled = os.path.join(bundled_data_dir(), "index.npz")
    m.build(db.index_items(), bundled_path=bundled)
    f = db.entries[0]["images"][0]["file"]
    im = cv2.imread(db.image_path(f))
    scr = np.full((1600, 2560, 3), 245, np.uint8)
    scr[300:300 + im.shape[0], 400:400 + im.shape[1]] = im
    res, st = m.find(scr)
    ok = bool(res) and res[0].image_id == f
    from prepscan import updater
    line = (f"selftest v{__version__}: updates={updater.mode_text()} bundled_index={os.path.exists(bundled)} "
            f"entries={len(db.entries)} match={ok} time={st.get('time', 0):.2f}s")
    print(line)
    out = os.environ.get("PREP_SELFTEST_OUT")
    if out:   # у віконній збірці Windows немає консолі — пишемо у файл
        with open(out, "w", encoding="utf-8") as f:
            f.write(line + "\n")
    return 0 if ok else 1


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    from prepscan.ui import run
    sys.exit(run())
