"""Readable errors: an unexpected error in any of the add-on's operators is reported in one line.

Without this, a bug reaches the user as Blender's raw Python traceback, with the work half done. `guard_all` wraps the
`execute`, `invoke` and `modal` of every operator class of the add-on once they are registered (Blender looks the
method up on each call, so the wrapper is what runs). The wrapper keeps the traceback in the text `ERRORS_TEXT`,
reports "<operator> failed: <error>" and returns CANCELLED, so Ctrl+Z goes back to before the operator ran.
"""

import functools
import traceback

import bpy

ERRORS_TEXT = "WW_Errors"
METHODS = ("execute", "invoke", "modal")
MARK = "_ww_guarded"


def record(label, details):
    """Append one error to the errors text. Returns the text's name."""
    text = bpy.data.texts.get(ERRORS_TEXT) or bpy.data.texts.new(ERRORS_TEXT)
    text.write("%s failed:\n%s\n" % (label, details.rstrip()))
    return text.name


def failed(operator, label, note=None):
    """Report the exception being handled in one line, keep its traceback. Returns {"CANCELLED"}. `note`: said in
    place of the Ctrl+Z hint (a run whose work was already removed)."""
    import sys
    error = sys.exc_info()[1]
    details = traceback.format_exc()
    print(details)
    try:
        name = record(label, details)
        where = "The text %s (Text Editor) has the details" % name
    except Exception:
        where = "The system console has the details"
    operator.report({"ERROR"}, "%s failed: %s. %s; %s"
                    % (label, str(error) or type(error).__name__, where,
                       note or "Ctrl+Z goes back to before it ran"))
    return {"CANCELLED"}


def guard(method, label):
    """`method` wrapped. The wrapper declares exactly the arguments the method does: Blender reads a callback's
    argument count and passes only that many (`execute(self, context)`, `invoke` / `modal(self, context, event)`)."""
    if method.__code__.co_argcount >= 3:
        @functools.wraps(method)
        def run(self, context, event):
            try:
                return method(self, context, event)
            except Exception:
                return failed(self, label)
    else:
        @functools.wraps(method)
        def run(self, context):
            try:
                return method(self, context)
            except Exception:
                return failed(self, label)
    setattr(run, MARK, True)
    return run


def operator_classes(package):
    """Every Operator subclass defined in `package` (the add-on's top module name)."""
    found, todo = [], list(bpy.types.Operator.__subclasses__())
    while todo:
        cls = todo.pop()
        todo.extend(cls.__subclasses__())
        module = cls.__module__ or ""
        if module == package or module.startswith(package + "."):
            found.append(cls)
    return found


def guard_all(package):
    """Wrap every registered operator of `package`. Returns how many classes were wrapped."""
    count = 0
    for cls in operator_classes(package):
        label = getattr(cls, "bl_label", None) or cls.__name__
        wrapped = False
        for name in METHODS:
            method = cls.__dict__.get(name)
            if method is None or getattr(method, MARK, False):
                continue
            setattr(cls, name, guard(method, label))
            wrapped = True
        count += wrapped
    return count
