"""Start the animexport GUI WITHOUT a console window (pythonw).
Anything the tool prints, and any crash, goes to animexport_log.txt next to this file
(a crash would otherwise close the window silently). For a visible console use
run_animexport_console.bat."""
import os
import runpy
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
log = open(os.path.join(HERE, "animexport_log.txt"), "w", encoding="utf-8", buffering=1)
sys.stdout = sys.stderr = log
sys.argv = [os.path.join(HERE, "animexport.py")]
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
except SystemExit:
    pass
except BaseException:
    traceback.print_exc()
    try:
        import tkinter.messagebox as mb
        mb.showerror("animexport crashed", traceback.format_exc()[-1500:] +
                     "\n\nFull log: animexport_log.txt")
    except Exception:
        pass
