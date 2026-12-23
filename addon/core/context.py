"""The object passed from stage to stage.

There is no global state between stages: everything a later stage needs from an earlier
one lives here, so any stage can be called on its own from a script.
"""

from types import SimpleNamespace

from .report import Report

# How a part joins the base model (`importer/part_list.py`): a split part of the same Role model (one skeleton, the
# model's own checks), a part of the base's own NPC body type or monster (bones it lacks copied on by name), or a model
# of another folder whose bones are all in the base (a garment).
MODEL_PART, OWN_PART, GARMENT = "model", "own", "garment"


def part(path, join):
    return SimpleNamespace(path=path, join=join)


class SetupContext:
    """One run's inputs and everything the stages have produced so far."""

    def __init__(self, model_path, shader_blend, export_root=None, report=None,
                 compendium_blend=None, second_model=None, npc_parts=None, parts=None):
        # Inputs.
        self.model_path = model_path      # Path to the .uemodel: the base part
        # The other parts, in order, each with the way it joins the base (`part`). The older two inputs build it: a
        # second part of the same model, and an NPC's or a monster's other parts.
        self.import_parts = list(parts or [])
        if second_model is not None:
            self.import_parts.append(part(second_model, MODEL_PART))
        self.import_parts += [part(p, OWN_PART) for p in (npc_parts or [])]
        self.shader_blend = shader_blend  # Path to the shader .blend
        self.compendium_blend = compendium_blend  # Path to the effect compendium, or None
        self.export_root = export_root    # Path, parent of `Client`; None if undetected
        self.slot_override = None         # {slot index: material package} a caller puts on the model's slots, or None

        # Filled by the stages.
        self.character = ""     # parsed from the mesh name
        self.scene = None       # WW_Scene
        self.armature = None
        self.mesh = None
        self.materials = {}     # material name -> bpy material
        self.json = {}          # material name -> MaterialJson
        self.model_materials = None  # where the model's materials live
        self.generations = None # hair and body shading
        self.images = {}        # file key -> bpy image
        self.outlines = {}      # material name -> its outline copy
        self.plan = None        # where every texture goes
        self.xinghen = None     # the compendium's XingHen group
        self.xinghen_nodes = {} # material name -> its XingHen node
        self.bangs = None       # the bangs half of the mesh
        self.lining_materials = []  # the materials of a lining mesh joined onto the model (model_import.add_lining)
        self.head_bone = False  # `GN_LightVectors` reads this character's head from its armature
        self.head_objects = {}  # template name -> this character's head empty, only in a file from an earlier version
        self.fur = {}           # fur material name -> template
        self.fur_groups = {}    # NG_FurAlpha, GN_FurFins as appended
        self.fur_images = {}    # fur material name -> its Fur_Tex image
        self.fur_tex_settings = None  # (interpolation, extension) of the fur texture
        self.glass = {}         # refraction material name -> template
        self.glass_group = None # NG_BlurGlass as appended
        self.glass_surface = None   # NG_BlurGlassSurface as appended
        self.heart_template = None  # WW - Heart as appended
        self.fx = {}            # worn material -> (group, [companion JSONs])
        self.fx_groups = {}     # the companion-effect compendium groups as appended
        self.fire_dissolve = {}         # material name -> fire-dissolve preset
        self.fire_dissolve_groups = {}  # its compendium groups as appended
        self.fire_dissolve_nodes = {}   # material name -> (body node, outline node)
        self.fire_dissolve_layout = None  # the compendium frame's offsets by role
        self.place_sprites = True   # Niagara sprites are always placed; there is no option
        # The panel's "Import Blueprint Meshes"; Run Setup sets it from the scene (off by
        # default there). A script that builds its own context gets the placer.
        self.import_related = True
        # The cues' effects at import; Run Setup turns it off (the State list places a buff's
        # effects on its first pick). A script gets them placed.
        self.place_cues = True
        self.import_kpose = False   # the panel's display-pose (Kpose) effects option
        self.buff_states = []       # the character's material buffs, for its own run and a related model's
        self.character_states = []  # custom-parameter states of character-shader parts, built last
        self.related = False        # a related model's own shading run (no placer)
        self.animate_materials = False  # key the particle inputs over age
        self.material_age = "SPAWN"     # else their value at this age
        self.decal_age = 0.4663         # a cue decal's age (s), the panel's field

        self.report = report if report is not None else Report()

    def __repr__(self):
        return "<SetupContext %s model=%s>" % (self.character or "?", self.model_path)

    # Views of `import_parts` for the readers that want one kind of part.
    @property
    def model_parts(self):
        """The split parts of the base's own Role model, in order."""
        return [p.path for p in self.import_parts if p.join == MODEL_PART]

    @property
    def second_model(self):
        """The first split part of the base's own model, or None."""
        found = self.model_parts
        return found[0] if found else None

    @property
    def npc_parts(self):
        """Every other part (an NPC's or a monster's own, or a garment), in order."""
        return [p.path for p in self.import_parts if p.join != MODEL_PART]

    @property
    def part_paths(self):
        """The base and every part, in order."""
        return [self.model_path] + [p.path for p in self.import_parts]


class SetupError(Exception):
    """A run that cannot continue at all -- the template scene is missing, say.

    Everything a run *can* carry on past goes to `ctx.report` instead.
    """
