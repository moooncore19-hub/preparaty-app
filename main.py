#!/usr/bin/env python3
"""Препарати — розпізнавання патоморфологічних препаратів на екрані."""
import sys


def _audio_report() -> str:
    """Чи завантажуються бібліотеки звуку в зібраній програмі і чи відповідає запис звуку комп'ютера."""
    import threading
    out = []

    def run() -> None:
        from prepscan import voice
        try:
            out.append(f"mics={len(voice.list_mics())}")
        except Exception as e:  # noqa: BLE001
            out.append(f"mics_error='{str(e)[:120]}'")
        out.append(f"mic_perm={voice.mic_permission()}")
        got = [0, 0.0]

        def cb(x) -> None:
            got[0] += len(x)

        try:
            import time
            src = voice.make_source("sys", cb)
            src.start()
            time.sleep(1.5)
            out.append(f"sys_audio=ok samples={got[0]} rate={src.rate} fail='{getattr(src, 'fail', '')}'")
            src.stop()
        except Exception as e:  # noqa: BLE001
            out.append(f"sys_audio='{type(e).__name__}: {str(e)[:120]}'")

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(30)
    return " ".join(out + (["audio=timeout"] if t.is_alive() else []))


def _audio_report_safe() -> str:
    """Те саме в окремому процесі: збій системної звукової бібліотеки не має зламати всю перевірку."""
    import os
    import subprocess
    import tempfile
    fd, path = tempfile.mkstemp(prefix="prep_audio_")
    os.close(fd)
    cmd = [sys.executable] + ([] if getattr(sys, "frozen", False) else [os.path.abspath(__file__)]) + ["--audiotest", path]
    try:
        code = str(subprocess.run(cmd, timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode)
    except subprocess.TimeoutExpired:
        code = "timeout"
    except OSError as e:
        code = str(e)
    with open(path, encoding="utf-8") as f:
        txt = f.read().strip()
    os.remove(path)
    return txt or f"audio_exit={code}"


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

    # вкладка «Питання»: база питань і пошук за текстом
    from prepscan.questions import load_bank
    bank = load_bank(bundled_data_dir())
    q_ok = False
    if bank is not None:
        it = next(x for x in bank.items if x.sub)
        r = bank.match(["Zoom Meeting", f"{it.number}. {it.text}", "Чат"])
        q_ok = bool(r) and r[0]["qid"] == it.qid
    ok = ok and q_ok

    # розпізнавання тексту на вбудованому зразку — лише звіт, на результат збірки не впливає
    ocr_line = ""
    try:
        from prepscan import ocr
        st_o = ocr.status()
        img = cv2.imdecode(np.fromfile(os.path.join(bundled_data_dir(), "ui", "ocr_test.png"), np.uint8),
                           cv2.IMREAD_COLOR)
        lines = [t for t, _ in ocr.recognize(img)] if st_o.get("backend") else []
        hit = bool(bank) and any(m["qid"] == "1-13.2" for m in bank.match(lines))
        # другий зразок — як у Word: великий масштаб, червоні хвилясті підкреслення перевірки правопису
        img2 = cv2.imdecode(np.fromfile(os.path.join(bundled_data_dir(), "ui", "ocr_test2.png"), np.uint8),
                            cv2.IMREAD_COLOR)
        lines2 = [t for t, _ in ocr.recognize(img2)] if st_o.get("backend") else []
        got2 = sorted({m["qid"] for m in bank.match(lines2)}) if bank else []
        st_o = ocr.status()
        import platform
        osn = ("macOS " + platform.mac_ver()[0]) if sys.platform == "darwin" else platform.platform()
        ocr_line = (f" os={osn} ocr={st_o.get('backend')} cyr={st_o.get('cyrillic')} ocr_match={hit}"
                    f" word_like={','.join(got2) or 'none'}"
                    f" used={st_o.get('used') or '-'} langs={','.join(st_o.get('langs') or [])}"
                    f" read='{' / '.join(lines)[:90]}' read2='{' / '.join(lines2)[:160]}'"
                    f" err={st_o.get('error') or '-'}")
    except Exception as e:  # noqa: BLE001
        ocr_line = f" ocr_error={type(e).__name__}: {e}"
    # голос: індекс формулювань (обов'язково) і бібліотеки звуку (лише звіт — на збірці немає мікрофона)
    voice_line = ""
    try:
        from prepscan.voiceq import load_index
        ix = load_index(bank, bundled_data_dir())
        r1 = ix.find("Расскажите, пожалуйста, про классификацию гипоксии", True)
        r2 = ix.find("Кто следующий, садитесь, пожалуйста", True)
        v_ok = bool(r1) and r1["items"][0].qid == "1-13.2" and r2 is None
    except Exception as e:  # noqa: BLE001
        v_ok, voice_line = False, f" voice_error={type(e).__name__}: {e}"
    ok = ok and v_ok
    voice_line = f" voice={v_ok}" + voice_line + " " + _audio_report_safe()
    line = (f"selftest v{__version__}: updates={updater.mode_text()} bundled_index={os.path.exists(bundled)} "
            f"entries={len(db.entries)} match={ok} questions={len(bank.items) if bank else 0}/{q_ok} "
            f"time={st.get('time', 0):.2f}s" + voice_line + ocr_line)
    print(line)
    out = os.environ.get("PREP_SELFTEST_OUT")
    if out:   # у віконній збірці Windows немає консолі — пишемо у файл
        with open(out, "w", encoding="utf-8") as f:
            f.write(line + "\n")
    return 0 if ok else 1


if __name__ == "__main__":
    if "--audiotest" in sys.argv:
        import os as _os
        with open(sys.argv[sys.argv.index("--audiotest") + 1], "w", encoding="utf-8") as _f:
            _f.write(_audio_report())
        _os._exit(0)
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    from prepscan.ui import run
    sys.exit(run())
