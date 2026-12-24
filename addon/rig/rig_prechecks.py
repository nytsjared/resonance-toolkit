"""The only conditions that abort a rig build.

Same shape as the import's pre-checks (`core/prechecks.py`), and the same `CheckResult`, so the
operator can report both the same way. Everything after these warns and continues.
"""

import bpy

from . import skeleton
from ..core.prechecks import CheckResult

# The operators Build Metarig and Generate Rig call. Build Metarig uses the **full**
# sample and deletes the face; the basic one has no hands at all.
METARIG_OPERATOR = "armature_human_metarig_add"

# Rigify is a bundled addon, not an extension, so unlike UEFormat its module name
# is fixed and no repository search is needed.
RIGIFY_MODULE = "rigify"


def rigify_operator_available():
    """True when Rigify's metarig operator is registered.

    The operator is checked, not the module, and with `dir()` rather than `hasattr`. In
    Blender 5.1 `bpy.ops.<anything>.<anything>` is built on demand and never raises, so
    `hasattr` answers True for operators that do not exist.
    """
    return METARIG_OPERATOR in dir(bpy.ops.object)


def enable_rigify():
    """Rigify is not enabled by default. Enable it, then re-check.

    Returns True when the operator is there afterwards. Enabling an addon that is already
    enabled is harmless, so this is safe to call unconditionally.
    """
    if rigify_operator_available():
        return True
    try:
        bpy.ops.preferences.addon_enable(module=RIGIFY_MODULE)
    except Exception:
        return False
    return rigify_operator_available()


def rigify_available():
    """The Rigify check as a CheckResult, enabling Rigify first if it is not already on."""
    name = "Rigify"
    if enable_rigify():
        return CheckResult(True, name)
    return CheckResult(False, name,
                       "bpy.ops.object.%s is not registered and the `%s` addon could not "
                       "be enabled" % (METARIG_OPERATOR, RIGIFY_MODULE))


def one_armature():
    """Exactly one imported armature with a human body: the file's only one, or the
    selected model's."""
    name = "one imported armature"
    found = skeleton.chosen_for_rig()
    if len(found) == 1:
        return CheckResult(True, name, found[0].name)
    if not found:
        return CheckResult(False, name, "no character in the file, and no monster or NPC with a human body -- "
                                        "import one with Run Setup first")
    return CheckResult(False, name, "%d of them: %s -- select the model to rig"
                                    % (len(found), ", ".join(o.name for o in found)))


def core_bones_present(armature):
    """The five bones that say this is a character skeleton."""
    name = "core bones"
    missing = skeleton.missing_core(armature)
    if not missing:
        return CheckResult(True, name)
    return CheckResult(False, name, "missing %s -- this is not a character skeleton"
                                    % ", ".join(missing))


def run(armature=None):
    """Every pre-check, in order. Returns the CheckResults.

    The bone check needs the armature check's result, so it runs after it; when the
    armature check fails the bone check is skipped rather than reported as a second failure
    of the same thing.
    """
    results = [rigify_available(), one_armature()]
    if results[-1].ok:
        armature = armature if armature is not None else skeleton.chosen_for_rig()[0]
        results.append(core_bones_present(armature))
    return results


def failures(results):
    return [result for result in results if not result.ok]
