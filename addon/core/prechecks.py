"""The pre-checks -- the only conditions that abort a run.

Everything after these warns and continues.
"""

import bpy

from . import paths

TEMPLATE_SCENE = "WW_Scene"


class CheckResult:
    __slots__ = ("ok", "name", "detail")

    def __init__(self, ok, name, detail=""):
        self.ok = ok
        self.name = name
        self.detail = detail

    def __str__(self):
        return "%s %s%s" % ("PASS" if self.ok else "FAIL", self.name,
                            " -- " + self.detail if self.detail else "")


def ueformat_operator_available():
    """True when UEFormat's import operator is registered.

    The operator is checked, not the module: UEFormat ships as an extension, so its module
    name carries the repository it was installed into.

    `hasattr(bpy.ops.uf, "import_uemodel")` cannot be used. In Blender 5.1
    `bpy.ops.<anything>.<anything>` is built on demand and never raises, so hasattr answers
    True for operators and whole modules that do not exist. `dir()` on the submodule
    enumerates the registered operators instead, and answers correctly.
    """
    return "import_uemodel" in dir(bpy.ops.uf)


def template_scene_in_blend(shader_blend):
    """The shader .blend must actually hold `WW_Scene`.

    Without the scene there is nothing for the scene setup to append and the run dies
    halfway through, so it is worth catching before anything is touched.
    Listing a library's contents loads nothing: the load only appends what is assigned to
    the target, and nothing is.
    """
    name = "%s in the shader .blend" % TEMPLATE_SCENE
    try:
        with bpy.data.libraries.load(str(shader_blend), link=False) as (source, _target):
            scenes = list(source.scenes)
    except Exception as error:
        return CheckResult(False, name, "%s could not be read: %s" % (shader_blend, error))
    if TEMPLATE_SCENE not in scenes:
        return CheckResult(False, name, "%s holds no scene named %s -- scenes: %s"
                                        % (shader_blend, TEMPLATE_SCENE,
                                           ", ".join(scenes) or "none"))
    return CheckResult(True, name)


def run(model_path, shader_blend, second_model=None, npc_parts=None):
    """The UEFormat, model and shader .blend checks, the second part's when there is one, the
    NPC parts' for an NPC's other parts (`model_path` being its base part), and whether a file
    that already holds `WW_Scene` has it active. Returns a list of CheckResult.

    Every check runs; nothing short-circuits, so one press reports every problem at once.
    """
    model_path = paths.to_path(model_path)
    shader_blend = paths.to_path(shader_blend)
    results = []

    has_ueformat = ueformat_operator_available()
    results.append(CheckResult(
        has_ueformat, "UEFormat import operator",
        "" if has_ueformat
        else "bpy.ops.uf.import_uemodel is not registered -- enable the UEFormat extension"))

    if model_path is None:
        results.append(CheckResult(False, "Model file", "no model chosen"))
    elif not model_path.is_file():
        results.append(CheckResult(False, "Model file", "not found: %s" % model_path))
    else:
        results.append(CheckResult(True, "Model file", str(model_path)))

    # A second part: the same model, nothing worn twice, one skeleton. Read from
    # the files, before the scene is replaced.
    second_model = paths.to_path(second_model)
    if second_model is not None:
        from ..importer import model_parts
        if not second_model.is_file():
            problem = "not found: %s" % second_model
        elif model_path is None or not model_path.is_file():
            problem = "the first part has to be chosen in Model"
        else:
            problem = model_parts.check(model_path, second_model)
        results.append(CheckResult(not problem, "Second part", problem or str(second_model)))

    # The NPC's other parts: on disk, no file chosen twice.
    npc_parts = [paths.to_path(p) for p in (npc_parts or []) if p]
    if npc_parts:
        from ..importer import npc_parts as parts
        problem = parts.check(model_path, npc_parts)
        results.append(CheckResult(not problem, "NPC parts",
                                   problem or ", ".join(p.name for p in npc_parts)))

    if shader_blend is None:
        results.append(CheckResult(False, "Shader .blend", "no shader .blend chosen"))
    elif not shader_blend.is_file():
        results.append(CheckResult(False, "Shader .blend", "not found: %s" % shader_blend))
    else:
        results.append(CheckResult(True, "Shader .blend", str(shader_blend)))
        results.append(template_scene_in_blend(shader_blend))

    # A file that holds `WW_Scene` imports into it, so a second character joins the first; but only
    # when that scene is the one in front.
    name = "%s is the active scene, or there is none" % TEMPLATE_SCENE
    if TEMPLATE_SCENE in bpy.data.scenes:
        active = bpy.context.window.scene if bpy.context.window else bpy.context.scene
        if active is not None and active.name == TEMPLATE_SCENE:
            results.append(CheckResult(True, name, "a character joins the scene"))
        else:
            results.append(CheckResult(
                False, name, "this file holds %s, but %s is active -- switch to %s to add a "
                             "character to it" % (TEMPLATE_SCENE,
                                                  active.name if active else "no scene",
                                                  TEMPLATE_SCENE)))
    else:
        results.append(CheckResult(True, name))

    return results


def failures(results):
    return [r for r in results if not r.ok]
