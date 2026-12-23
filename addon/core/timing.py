"""Wall-clock timings of the long buttons (Run Setup, Import Animation, Import Effects), for finding slow imports.

Each button opens a run (`begin`), its stages mark their time (`mark`), and `end` writes one line per run to the text
block `WW_Timing` and the console: the stages, the operator's total, and -- measured by a one-shot timer -- how long
Blender takes after the operator returns until its event loop runs again (redraws, undo step, queued callbacks), which
a script that calls the functions directly never sees. Cheap: a few `perf_counter` calls per run.
"""

import time

import bpy

TEXT = "WW_Timing"
_run = None


def begin(name):
    global _run
    _run = {"name": name, "t0": time.perf_counter(), "last": time.perf_counter(), "marks": []}


def mark(label):
    """The time since the previous mark (or the start) under `label`."""
    if _run is None:
        return
    now = time.perf_counter()
    _run["marks"].append((label, now - _run["last"]))
    _run["last"] = now


def end(detail=""):
    """Close the run: its line now, then the time back to idle once the event loop runs again."""
    global _run
    run, _run = _run, None
    if run is None:
        return
    done = time.perf_counter()
    stages = ", ".join("%s %.1f s" % (label, seconds) for label, seconds in run["marks"])
    line = "%s: %.1f s in the operator%s%s" % (run["name"], done - run["t0"], " (" + stages + ")" if stages else "",
                                               "; " + detail if detail else "")

    def idle():
        write("%s; back to idle %.1f s after it returned" % (line, time.perf_counter() - done))
        return None
    try:
        bpy.app.timers.register(idle, first_interval=0.0)
    except Exception:
        write(line)


def write(line):
    print("WW Timing: " + line)
    text = bpy.data.texts.get(TEXT) or bpy.data.texts.new(TEXT)
    text.write(time.strftime("%H:%M:%S ") + line + "\n")
