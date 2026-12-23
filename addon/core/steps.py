"""Jobs that run in steps: generators that yield a progress label between pieces of work. Pure Python, no bpy.

A job yields either a label or (label, fraction), fraction being how far through it is (0 to 1, or None when not
known). Its `return` value is the result. A job that calls another job uses `yield from`. `ui/stepped.py` runs a job
in steps from a button; `run_through` runs it at once, for scripts and background runs.
"""


def split(shown):
    """(label, fraction) of what a job yielded."""
    if isinstance(shown, tuple):
        return (shown[0] if shown else ""), (shown[1] if len(shown) > 1 else None)
    return (shown or ""), None


def run_through(job, progress=None):
    """Run `job` at once, start to end, telling `progress` (anything with `step(label, fraction)`, or None) each
    label. Returns the job's result."""
    while True:
        try:
            shown = next(job)
        except StopIteration as stop:
            return stop.value
        if progress is not None:
            label, fraction = split(shown)
            if label:
                progress.step(label, fraction)


def run_stages(job, on_stage=None):
    """Run a job that yields (index, count, label) stages at once, calling `on_stage(index, count, label)` before
    each. Returns the job's result."""
    while True:
        try:
            stage = next(job)
        except StopIteration as stop:
            return stop.value
        if on_stage is not None:
            on_stage(*stage)


def stages(job, prefix=""):
    """A job's (index, count, label) stages as progress labels ("building the materials (5/8)"), each starting with
    `prefix` when given. Returns the job's result."""
    while True:
        try:
            index, count, label = next(job)
        except StopIteration as stop:
            return stop.value
        text = "%s (%d/%d)" % (label, index + 1, count)
        yield ("%s: %s" % (prefix, text) if prefix else text), index / max(1, count)


# What a job changed on data that was there before it started, to put back if it is cancelled. A job running in steps
# collects these (`collecting`); a job run at once has nothing to cancel, so `on_cancel` and `after_cancel` do nothing
# then.
_undos = None
_afters = None
_notes = None


def on_cancel(undo):
    """Have `undo()` run if the running job is cancelled, before what it made is removed (newest first)."""
    if _undos is not None:
        _undos.append(undo)


def after_cancel(redo):
    """Have `redo()` run if the running job is cancelled, after what it made is removed (in the order given): for
    state worked out from what the scene holds, which is worked out again once the job's part is gone. Each `redo`
    is kept once."""
    if _afters is not None and redo not in _afters:
        _afters.append(redo)


def cancel_note(text):
    """Have `text` added to the message a cancel shows: for what the job changed that a cancel cannot bring back.
    Each `text` is kept once."""
    if _notes is not None and text not in _notes:
        _notes.append(text)


class collecting:
    """While the block runs, `on_cancel` adds to `undos`, `after_cancel` to `afters` and `cancel_note` to `notes`."""

    def __init__(self, undos, afters=None, notes=None):
        self.undos, self.afters, self.notes = undos, afters, notes

    def __enter__(self):
        global _undos, _afters, _notes
        self.outer = _undos, _afters, _notes
        _undos, _afters, _notes = self.undos, self.afters, self.notes
        return self.undos

    def __exit__(self, *_exc):
        global _undos, _afters, _notes
        _undos, _afters, _notes = self.outer
        return False


def stepping():
    """Whether the job running now runs in steps (a button), not at once (a script)."""
    return _undos is not None
