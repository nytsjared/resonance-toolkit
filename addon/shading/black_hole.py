"""Daniya's black hole: her star material, the portal meshes drawn through it, and the scene state.

The star is a finished asset in the compendium (`WW - DaniyaFXMaterial`); the addon copies it onto every
`bEffectSpaceWrite` JSON (`routing.is_effect_space`): Daniya's `Fx`, on her `_Up2` part, and marks its material
(`SURFACE_MARK`). The black hole itself is the game's own effect: her buffs' cues place meshes whose materials read the
effect space. Those meshes stay in the cue's collection and are drawn through the star's own faces. A geometry-node
modifier (`GN_ES_ViewRay`) casts a ray from the scene camera through every point of the mesh onto the star and writes
where it hit; the material (`NG_ES_ViewPush`) keeps only the part the star's picture marks and pushes it along the ray to
just in front of the star. It shows in the camera view and in a render, and needs no view layer or compositor entry.

Steps:

* `prepare` (stage 5) -- append the template the material stage copies onto the star's JSON.
* `add_objects` (stage 7) -- marks the star's material; appends nothing.
* `make_portals` -- called by the placer for a cue's objects that read the effect space.
* `marking_surface` / `follow` -- the star object, slot, UV map and picture of a character; the portals switch with
  the star's visibility.
* `scene_state` (stage 7, and Refresh Scene Effects) -- every portal mesh is checked and repaired, and follows its
  star. With `convert`, a scene made before the portals is converted (`drop_old_route`).

Older scenes drew the black hole with a view layer, a compositor entry and an AOV of their own; the conversion at the
end of this file puts those meshes into the cue collections, gives them the portal and removes the old parts.
"""

from collections import namedtuple

import bpy

from . import heart, routing
from ..core import modifiers, multi, naming

# The portal route.
VIEW_PUSH_GROUP = "GN_ES_ViewRay"       # the geometry group that finds, for every point of a portal mesh, where it meets the star
PUSH_SHADER_GROUP = "NG_ES_ViewPush"    # the shader group that clips the effect to the star's picture and pushes it
PUSH_NODE, UV_NODE, MASK_NODE = "View Push", "View UV", "Clip Mask Image"
PUSH_FRAME_LABEL = "Clip to the mask"
PUSH_FRAME = "Frame " + PUSH_FRAME_LABEL
VIEW_UV = "ww_view_uv"                  # the point attribute the Attribute node reads
MAX_PUSH = 0.3                          # the material's max vertex displacement, metres
PUSH_GAP = 0.012                        # how far in front of the star the portal is drawn, metres
# The modifier's inputs by name. They are looked up by name at run time; another identifier is reported and used.
RAY_INPUTS = {"Surface": "Socket_2", "Surface Slot": "Socket_3", "UV Map": "Socket_4", "Level": "Socket_5",
              "Facing Limit": "Socket_6"}
LEVEL, FACING_LIMIT = 2, 0.1
SPAWNER_LEVEL = 0                       # a stream spawner's planes are small and change every frame: no extra subdivision
SURFACE_MARK = "ww_view_surface"        # on a material: its faces are the ones portal effects are seen through
STAR_PREFIX = "WW_EffectSpace_"         # the star material's name, for scenes set up before the mark existed
# Drawn larger so it fills the marked faces from every side. Key: the leaf of the object's `ww_mesh`.
COVER = {"Mod_Plane_12004": 1.75}
COVER_DONE = "ww_portal_cover"          # on an object: the factor already applied
PORTAL_COPY = "__Portal"                # a material copy made for a portal whose original is used elsewhere
BLOCKED = "ww_portal_blocked"           # on an object: its material could not take the view push
WAITING = "ww_portal_waiting"           # on an object hidden until the view-push groups can be appended


Marked = namedtuple("Marked", "obj slot uv_name image material")


def wanted(ctx):
    return any(routing.is_effect_space(m) for m in ctx.json.values())


# ------------------------------------------------------------------------------ the template

def prepare(ctx):
    """Append the template, once, before the material stage copies it."""
    ctx.effect_space_template = None
    if not wanted(ctx):
        return None
    ctx.effect_space_template = heart.append_material(
        ctx, routing.EFFECT_SPACE, "blackhole",
        "the EffectSpace material keeps the shader file's body template")
    return ctx.effect_space_template


# ------------------------------------------------------------------------------ the objects

def add_objects(ctx):
    """The black hole itself is the character's own effect: its buffs' gameplay cues (Daniya's SH and SH02) place
    meshes whose materials read the effect space (`make_portals`). Nothing is appended here. The star's material
    is marked, so the portals can find its faces; the star's copy loses the old layer's output node, which the
    template of a shader file that was not updated yet still carries. Returns [] (the objects come with the cues)."""
    stars = [name for name in ctx.materials if routing.is_effect_space(ctx.json.get(name))]
    for name in stars:
        material = ctx.materials.get(name)
        if material is None:
            continue
        material[SURFACE_MARK] = True
        _drop_old_output(material)
    return []


# ------------------------------------------------------------------------------ Solid view

SOLID_TAG = "ww_solid_hide"             # solid_view's tag


def view_push_modifier(obj):
    """The portal mesh's view-push modifier, or None."""
    if obj.type != "MESH":
        return None
    return next((md for md in obj.modifiers
                 if md.type == "NODES" and md.node_group is not None
                 and naming.strip_suffix(md.node_group.name) == VIEW_PUSH_GROUP), None)


def tag_portals(scene):
    """Give every portal mesh the Solid-view tag, valued with the name of its view-push modifier, so that modifier is
    switched off while every 3D view is Solid (solid_view). Only the viewport state of the modifier is ever changed
    there, never the render setting. A mesh already tagged is left alone. Returns the names of the objects tagged."""
    tagged = []
    for obj in scene.objects:
        md = view_push_modifier(obj)
        if md is not None and obj.get(SOLID_TAG) != md.name:
            obj[SOLID_TAG] = md.name
            tagged.append(obj.name)
    if tagged:
        from . import solid_view
        solid_view.apply_now()              # with no 3D view open it changes nothing
    return tagged


# ------------------------------------------------------------------------------ the star

def _may_carry_star(obj, armature):
    from ..effects import placer, related
    if obj.type != "MESH" or obj.get(placer.CUE_PROPERTY) or obj.get(related.INSTANCE_PROPERTY) \
            or view_push_modifier(obj) is not None:
        return False
    if not any(md.type == "ARMATURE" and md.object == armature for md in obj.modifiers):
        return False
    if obj.get(placer.PLACED):          # only the character's own blueprint attachments (Daniya's Up2)
        return bool(obj.get("ww_component")) and not obj.get("ww_group") and not obj.get("ww_combiner_source")
    return True


def _marked_slots(obj, by_name):
    return [i for i, slot in enumerate(obj.material_slots) if slot.material is not None
            and (naming.strip_suffix(slot.material.name).startswith(STAR_PREFIX) if by_name
                 else slot.material.get(SURFACE_MARK))]


def has_star(ctx):
    """The character being set up has a star: a marked material on its objects, or a star JSON in its materials."""
    armature = getattr(ctx, "armature", None)
    if armature is not None and marking_surface(armature) is not None:
        return True
    return wanted(ctx) if getattr(ctx, "json", None) else False


def marking_surface(armature, report=None):
    """The faces this character's portals are seen through: a `Marked` (object, material slot, UV map name, mask
    picture, material), or None.

    The candidates are the character's own meshes (their Armature modifier names this armature; no cue objects, no
    clip instance parts, no portal) with a marked material; a scene set up before the mark existed is found by the
    star material's name, and that material is marked then. With several, the imported part wins, then the first one
    drawn, by name. No UV map or no mask picture on the material: None, and `report` says why."""
    candidates = [o for o in armature.children_recursive if _may_carry_star(o, armature)]
    found = [(o, _marked_slots(o, False)) for o in candidates]
    found = [(o, s) for o, s in found if s]
    if not found:
        found = [(o, _marked_slots(o, True)) for o in candidates]
        found = [(o, s) for o, s in found if s]
        for obj, slots in found:
            for index in slots:
                obj.material_slots[index].material[SURFACE_MARK] = True
    if not found:
        return None
    from ..effects import placer
    found.sort(key=lambda pair: (bool(pair[0].get(placer.PLACED)), bool(pair[0].hide_render), pair[0].name))
    obj, slots = found[0]
    if len(found) > 1 and report is not None:
        report.warn("blackhole", "black hole: %d objects carry the marked faces of %s; the portal uses %s"
                    % (len(found), armature.name, obj.name))
    slot = slots[0]
    material = obj.material_slots[slot].material
    uv = obj.data.uv_layers.active_render
    node = material.node_tree.nodes.get("MainTex") if material.node_tree is not None else None
    image = node.image if node is not None else None
    if uv is None or image is None:
        if report is not None:
            report.warn("blackhole", "black hole: %s has no mask picture / no UV map, so the black hole stays hidden"
                        % material.name)
        return None
    if uv.name != "UV0" and report is not None:
        report.note("blackhole: the star of %s uses the UV map %s" % (armature.name, uv.name))
    return Marked(obj, slot, uv.name, image, material)


# ------------------------------------------------------------------------------ the groups

def _compendium(ctx=None):
    from ..core import prefs
    from . import effect_compendium
    shader = getattr(ctx, "shader_blend", None) or prefs.shader_blend()
    chosen = getattr(ctx, "compendium_blend", None) or prefs.compendium_blend()
    return effect_compendium.compendium_path(shader, chosen)


def view_push_groups(ctx=None, report=None):
    """{name: group} of the geometry group and the shader group, appended from the compendium when the file lacks
    them; None (one warning) when either is missing."""
    found = {}
    for name in (VIEW_PUSH_GROUP, PUSH_SHADER_GROUP):
        group = next((g for g in bpy.data.node_groups if naming.strip_suffix(g.name) == name), None)
        if group is not None:
            found[name] = group
    missing = [n for n in (VIEW_PUSH_GROUP, PUSH_SHADER_GROUP) if n not in found]
    if missing:
        path = _compendium(ctx)
        if path is not None:
            found.update(multi.append_groups(path, missing, report, "blackhole"))
            multi.keep(found.values())
    if len(found) < 2:
        if report is not None:
            report.warn("blackhole", "the effect compendium has no view-push groups: install them, then press "
                                     "Refresh Scene Effects")
        return None
    if not found[VIEW_PUSH_GROUP].is_modifier:
        found[VIEW_PUSH_GROUP].is_modifier = True
    return found


# ------------------------------------------------------------------------------ the materials

def _active_output(tree):
    return next((n for n in tree.nodes if n.bl_idname == "ShaderNodeOutputMaterial" and n.is_active_output), None)


def _mask_image(material):
    node = material.node_tree.nodes.get(MASK_NODE) if material.node_tree is not None else None
    return node.image if node is not None else None


def _has_push(material):
    return material.node_tree is not None and material.node_tree.nodes.get(PUSH_NODE) is not None


def _blocked(material):
    """Why the view push cannot be put into this material, or None."""
    tree = material.node_tree
    out = _active_output(tree) if tree is not None else None
    if out is None or not out.inputs["Surface"].links:
        return "it has no shader on its Material Output"
    if out.inputs["Displacement"].links:
        return "its Material Output already has a Displacement"
    return None


def insert_view_push(material, group, image):
    """Put the shader group between whatever feeds Material Output > Surface and the output, with the Attribute node
    that reads the texture coordinates the modifier writes and the picture node whose alpha is the mask."""
    tree = material.node_tree
    nodes = tree.nodes
    out = _active_output(tree)
    link = out.inputs["Surface"].links[0]
    source = link.from_socket
    push = nodes.new("ShaderNodeGroup")
    push.name = push.label = PUSH_NODE
    push.node_tree = group
    attribute = nodes.new("ShaderNodeAttribute")
    attribute.name = attribute.label = UV_NODE
    attribute.attribute_type, attribute.attribute_name = "GEOMETRY", VIEW_UV
    mask = nodes.new("ShaderNodeTexImage")
    mask.name = mask.label = MASK_NODE
    mask.extension = "CLIP"
    mask.interpolation = "Linear"
    frame = nodes.new("NodeFrame")
    frame.name = PUSH_FRAME
    frame.label = PUSH_FRAME_LABEL
    frame.label_size = 20
    frame.shrink = True
    push.location = (out.location.x + 320.0, out.location.y)
    attribute.location = (out.location.x - 320.0, out.location.y + 300.0)
    mask.location = (out.location.x, out.location.y + 300.0)
    out.location = (out.location.x + 680.0, out.location.y)
    for node in (push, attribute, mask):
        node.parent = frame
    tree.links.remove(link)
    tree.links.new(source, push.inputs["Effect"])
    tree.links.new(push.outputs["Shader"], out.inputs["Surface"])
    tree.links.new(push.outputs["Displacement"], out.inputs["Displacement"])
    tree.links.new(attribute.outputs["Vector"], mask.inputs["Vector"])
    tree.links.new(mask.outputs["Alpha"], push.inputs["Mask Alpha"])
    for item in group.interface.items_tree:        # new sockets read 0 on existing nodes: set every default
        if getattr(item, "item_type", "") == "SOCKET" and item.in_out == "INPUT" and hasattr(item, "default_value") \
                and item.name in push.inputs:
            push.inputs[item.name].default_value = item.default_value
    push.inputs["UseViewPush"].default_value = True
    push.inputs["Push Gap"].default_value = PUSH_GAP
    material.displacement_method = "DISPLACEMENT"
    material.max_vertex_displacement = MAX_PUSH
    mask.image = image
    return push, mask


def _other_users(material, portals):
    """Does an object that is not a portal mesh wear this material?"""
    users = bpy.data.user_map(subset=[material]).get(material, set())
    for user in users:
        if isinstance(user, bpy.types.Object):
            wearers = [user]
        elif isinstance(user, bpy.types.Mesh):
            wearers = [o for o in bpy.data.objects if o.data == user]
        else:
            continue
        if any(o not in portals and view_push_modifier(o) is None for o in wearers):
            return True
    return False


def _portal_copy(material, image):
    """A copy of `material` for this picture, named `<name>__Portal`; an earlier one for the same picture is reused."""
    base = material.name.split(PORTAL_COPY)[0] + PORTAL_COPY
    for other in bpy.data.materials:
        if other.name.startswith(base) and _has_push(other) and _mask_image(other) == image:
            return other
    copy = material.copy()
    copy.name = base
    return copy


def _set_up_materials(obj, groups, found, portals, report):
    """The view push in every slot material of one portal mesh. Returns (materials set up, blocked)."""
    image = found.image if found is not None else None
    done = 0
    for slot in obj.material_slots:
        material = slot.material
        if material is None or material.node_tree is None:
            continue
        if _has_push(material) and (found is None or _mask_image(material) == image):
            continue
        if not _has_push(material):
            why = _blocked(material)
            if why is not None:
                report.warn("blackhole", "black hole: %s cannot take the view push (%s), so %s draws nothing"
                            % (material.name, why, obj.name))
                return done, True
        if _has_push(material) or _other_users(material, portals):
            copy = _portal_copy(material, image)
            report.note("blackhole: %s is used elsewhere or with another picture: %s is used for %s"
                        % (material.name, copy.name, obj.name))
            slot.material = material = copy
        if not _has_push(material):
            insert_view_push(material, groups[PUSH_SHADER_GROUP], image)
        elif _mask_image(material) != image:
            material.node_tree.nodes[MASK_NODE].image = image
        done += 1
    return done, False


# ------------------------------------------------------------------------------ the modifier

def _same(a, b):
    if isinstance(a, float) or isinstance(b, float):
        try:
            return abs(float(a) - float(b)) < 1e-6
        except (TypeError, ValueError):
            return False
    return a == b


def _write_inputs(md, values, report=None):
    """Write the ray group's inputs by name. Only a value that differs is written. Returns True when one changed."""
    ids = modifiers.input_identifiers(md.node_group)
    changed = False
    for name, value in values.items():
        identifier = ids.get(name)
        if identifier is None:
            if report is not None:
                report.warn("blackhole", "the group %s has no input %s" % (md.node_group.name, name))
            continue
        if identifier != RAY_INPUTS.get(name) and report is not None:
            report.warn("blackhole", "the input %s of %s is %s, not %s; %s is used"
                        % (name, md.node_group.name, identifier, RAY_INPUTS.get(name), identifier))
        if not _same(modifiers.get_input(md, identifier), value):
            modifiers.set_input(md, identifier, value)
            changed = True
    return changed


def _ray_values(found, live=True, full=True):
    """The modifier's inputs for a star; the surface is empty for no star or one that is not `live`. Without `full`
    only the three that name the star (the others may have been set by hand)."""
    surface = found.obj if found is not None and live else None
    values = {"Surface": surface, "Surface Slot": found.slot if found is not None else -1,
              "UV Map": found.uv_name if found is not None else "UV0"}
    if full:
        values.update({"Level": LEVEL, "Facing Limit": FACING_LIMIT})
    return values


def _spawner_property():
    from ..effects import particle_spawn
    return particle_spawn.SPAWNER_PROPERTY


def _surface_of(md):
    ids = modifiers.input_identifiers(md.node_group)
    identifier = ids.get("Surface")
    return modifiers.get_input(md, identifier) if identifier is not None else None


def _cover(obj):
    """The plane is drawn larger (`COVER`), once."""
    from ..effects import effect_sources
    factor = COVER.get(effect_sources.leaf(str(obj.get("ww_mesh", ""))))
    if factor is None:
        return False
    done = obj.get(COVER_DONE)
    if done is not None and _same(done, factor):
        return False
    obj.scale = obj.scale * (factor / (float(done) if done else 1.0))
    obj[COVER_DONE] = factor
    return True


# ------------------------------------------------------------------------------ the portals

def build_portals(scene, report, objects, armature, groups):
    """The portal route for the meshes of `objects` (pivots and empties are skipped), seen through `armature`'s
    star. Returns a report note."""
    meshes = [o for o in objects if o.type == "MESH"]
    if not meshes:
        return "black hole: no portal meshes"
    if armature is None:
        report.warn("blackhole", "black hole: %s have no character to be seen through, so they are left as they are"
                    % ", ".join(o.name for o in meshes))
        return "black hole: no character for %d portal mesh(es)" % len(meshes)
    found = marking_surface(armature, report)
    if found is None:
        report.warn("blackhole", "black hole: %s has no marked faces, so its portal draws nothing" % armature.name)
    portals = set(meshes)
    set_up, hidden = 0, []
    for obj in meshes:
        count, blocked = _set_up_materials(obj, groups, found, portals, report)
        set_up += count
        md = view_push_modifier(obj)
        fresh = md is None
        if fresh:
            md = obj.modifiers.new(VIEW_PUSH_GROUP, "NODES")
            md.node_group = groups[VIEW_PUSH_GROUP]
            md.show_viewport = md.show_render = True      # Solid view switches the viewport one itself (`tag_portals`)
        values = _ray_values(found, full=fresh)
        if fresh and obj.get(_spawner_property()):
            values["Level"] = SPAWNER_LEVEL
        if blocked:
            values["Surface"], values["Surface Slot"] = None, -1
            obj[BLOCKED] = True
            hidden.append(obj.name)
        elif BLOCKED in obj:
            del obj[BLOCKED]
        _write_inputs(md, values, report)
        _cover(obj)
    tag_portals(scene)
    if hidden:
        return "black hole: %d portal mesh(es) hidden (%s)" % (len(hidden), ", ".join(hidden))
    return "black hole: %d portal mesh(es) clipped to %s (%d material(s) set up)" % (
        len(meshes), found.obj.name if found is not None else "no star", set_up)


def _wait(objects, remember=False):
    """Hide portal meshes that cannot be clipped yet (the groups are missing), so nothing draws unclipped. `remember`
    keeps whether each one was shown, for `_unwait`; a freshly placed mesh is hidden by the placer anyway."""
    for obj in objects:
        if obj.type != "MESH" or WAITING in obj:
            continue
        bits = 1
        if remember:
            bits |= (2 if not obj.hide_render else 0) | (4 if not obj.hide_viewport else 0)
        obj[WAITING] = bits
        obj.hide_render = obj.hide_viewport = True


def _unwait(obj):
    bits = int(obj.get(WAITING, 1))
    if bits & 2:
        obj.hide_render = False
    if bits & 4:
        obj.hide_viewport = False
    del obj[WAITING]


def make_portals(ctx, objects, groups=None):
    """The portal route for a cue's objects: the view-push modifier, the view push in their materials, the plane's
    cover. Returns a report note. Without the view-push groups the meshes are hidden until they can be appended."""
    if groups is None:
        groups = view_push_groups(ctx, ctx.report)
        if groups is None:
            _wait(objects)
            return "black hole: the view-push groups are missing, so %d object(s) stay hidden" % len(objects)
    return build_portals(ctx.scene, ctx.report, objects, getattr(ctx, "armature", None), groups)


def portal_meshes(scene):
    return [o for o in scene.objects if view_push_modifier(o) is not None]


def owner_of(obj):
    """The character armature above a portal mesh (the one with a star when several are above it), or None."""
    seen, first = obj.parent, None
    while seen is not None:
        if seen.type == "ARMATURE":
            if first is None:
                first = seen
            if marking_surface(seen) is not None:
                return seen
        seen = seen.parent
    return first


def follow(armature):
    """The portals of `armature` read the star while it is drawn and nothing while it is hidden for render. Called
    by the State list after it shows or hides parts, and by the scene state. The eye icon, a keyed visibility and a
    collection excluded in a view layer are not followed; they take effect at the next call. Returns the number of
    portal meshes changed."""
    from ..states import state_list
    found = marking_surface(armature)
    live = found is not None and not found.obj.hide_render
    changed = 0
    for obj in bpy.data.objects:
        md = view_push_modifier(obj)
        if md is None or obj.get(BLOCKED) or not state_list.owned(armature, obj):
            continue
        if _write_inputs(md, _ray_values(found, live, full=False)):
            changed += 1
        from ..effects import particle_spawn
        particle_spawn.sync_clock(obj)          # a cue's spawner has its clock only while it is shown
    return changed


# ------------------------------------------------------------------------------ scene state

def _repair_needed(obj, found):
    """A portal mesh whose material lost the view push, or whose modifier has no star while the character has one."""
    if obj.get(BLOCKED):
        return False
    for slot in obj.material_slots:
        if slot.material is not None and slot.material.node_tree is not None and not _has_push(slot.material):
            return True
    return found is not None and _surface_of(view_push_modifier(obj)) is None and not found.obj.hide_render


def _waiting_meshes(scene):
    return [o for o in scene.objects if o.type == "MESH" and WAITING in o]


def _portal_state(scene, report):
    """Every portal mesh is checked and repaired, then follows its star's visibility; meshes that waited for the
    view-push groups get another try. Returns whether a portal with a star is there."""
    portals = portal_meshes(scene)
    owners, repair = {}, {}
    for obj in portals:
        armature = owner_of(obj)
        owners[obj] = armature
        if armature is not None and _repair_needed(obj, marking_surface(armature)):
            repair.setdefault(armature, []).append(obj)
    waiting = _waiting_meshes(scene)
    for obj in waiting:
        armature = owner_of(obj)
        if armature is not None:
            repair.setdefault(armature, []).append(obj)
    if repair:
        groups = view_push_groups(None, report)
        if groups is not None:
            for armature, objects in repair.items():
                for obj in objects:
                    if WAITING in obj:
                        _unwait(obj)
                report.note(build_portals(scene, report, objects, armature, groups))
        else:
            _wait([o for objects in repair.values() for o in objects], remember=True)
    portals = portal_meshes(scene)
    for obj in portals:
        owners.setdefault(obj, owner_of(obj))
    for armature in {a for a in owners.values() if a is not None}:
        follow(armature)
    tag_portals(scene)
    present = [o for o in portals if _surface_of(view_push_modifier(o)) is not None]
    names = sorted({owners[o].name for o in present if owners.get(o) is not None})
    report.note("blackhole: %s" % ("%d portal mesh(es) on %s" % (len(present), ", ".join(names)) if present
                                   else "none"))
    return bool(present)


def scene_state(scene, report, convert=False):
    """The whole scene decides: every portal mesh is checked, repaired and made to follow its star; the Solid-view tag
    is set. A scene that still holds parts of the old layer route is converted when `convert` is set (Update Scene
    Dependencies and Refresh Scene Effects); otherwise it is only reported. Returns whether a portal with a star
    is there."""
    old = _old_parts(scene)
    if old:
        if convert:
            drop_old_route(scene, report)
        elif old_portals(scene):
            report.warn("blackhole", "this scene still has the old black-hole objects: press Update Scene Dependencies")
        else:
            report.note("blackhole: the shader file still holds the old black-hole layer: run its install script")
    return _portal_state(scene, report)


# ------------------------------------------------------------------------------ scenes made before the portals
#
# Those drew the black hole with a view layer, a compositor entry and an AOV of their own. These names exist only
# so such a scene can be found and converted; nothing here is used for a new scene.

_OLD_ROOT = "EffectSpace"                 # the collection and the view layer
_OLD_SUFFIX = "_EffectSpace"              # a buff's meshes were in `<cue collection>_EffectSpace` under the root
_OLD_OWNER = "ww_effect_space_of"         # on such a collection: the name of the armature it was made for
_OLD_ENTRY = "WW_EffectSpace"             # the compositor stack entry
_OLD_GROUPS = ("WW_EffectSpace", "CMP_EffectSpace")
_OLD_AOV = "EffectSpace"
_OLD_SWITCH = "UseEffectSpace"            # the compositor input of files before the stack
_OLD_PIVOT = "Daniya_ES_Pivot"            # the hand-built set's pivot, and the set
_OLD_SET = "BlackHole"
_FACING = "WW Face Camera"                # the placer's name for a pivot's Copy Rotation


def _old_root(scene):
    return next((c for c in scene.collection.children_recursive if naming.strip_suffix(c.name) == _OLD_ROOT), None)


def _old_sets(scene):
    """The collections that hold the objects the old route placed: those under the root that were made for a
    character, and the hand-built `BlackHole` set an older file carries (wherever it is)."""
    found = []
    root = _old_root(scene)
    for child in (root.children_recursive if root is not None else ()):
        if child.get(_OLD_OWNER) is not None:
            found.append(child)
    for child in scene.collection.children_recursive:
        if naming.strip_suffix(child.name) == _OLD_SET and child not in found:
            found.append(child)
    return found


def old_portals(scene):
    """The objects the old route left in the scene."""
    found = []
    for collection in _old_sets(scene):
        found.extend(collection.all_objects)
    return list(dict.fromkeys(found))


def _owner(collection):
    """The armature an old set belongs to: its tag, else the hand-built pivot's Child Of target, else the armature up
    a mesh's parent chain."""
    named = collection.get(_OLD_OWNER)
    found = bpy.data.objects.get(named) if named else None
    if found is not None and found.type == "ARMATURE":
        return found
    for obj in collection.all_objects:
        if naming.strip_suffix(obj.name) == _OLD_PIVOT:
            held = next((c for c in obj.constraints if c.type == "CHILD_OF" and c.target is not None), None)
            if held is not None:
                return held.target if held.target.type == "ARMATURE" else _armature_above(held.target)
    for obj in collection.all_objects:
        seen = _armature_above(obj)
        if seen is not None:
            return seen
    return None


def _armature_above(obj):
    seen = obj
    while seen is not None:
        if seen.type == "ARMATURE":
            return seen
        seen = seen.parent
    return None


def old_collections(scene, armature):
    """The old sets that are this armature's (Remove Character takes them with the character)."""
    return [c for c in _old_sets(scene) if _owner(c) == armature]


def _drop_old_output(material):
    """Take the old layer's AOV output node out of a material; its surface is untouched. Returns whether one went."""
    tree = material.node_tree
    if tree is None:
        return False
    nodes = [n for n in tree.nodes if n.type == "OUTPUT_AOV" and n.aov_name == _OLD_AOV]
    for node in nodes:
        tree.nodes.remove(node)
    return bool(nodes)


def _star_materials():
    """The materials that can carry the old output: the star's (by the mark or by its name)."""
    return [m for m in bpy.data.materials if m.node_tree is not None
            and (m.get(SURFACE_MARK) or m.name.startswith(STAR_PREFIX))]


def _parked_old(scene):
    held = _parked(scene)
    return any(name == _OLD_ROOT or _OLD_AOV in aovs for name, aovs in held.items())


def _parked(scene):
    from ..importer import compositor
    return compositor.parked(scene)


def _old_parts(scene):
    """The names of the old route's parts this scene still has (empty: nothing to convert)."""
    found = []
    if _old_root(scene) is not None:
        found.append("collection")
    if scene.view_layers.get(_OLD_ROOT) is not None:
        found.append("view layer")
    if any(e.name == _OLD_ENTRY or (e.node_group is not None and naming.same(e.node_group.name, _OLD_ENTRY))
           for e in getattr(scene, "compositor_effects", ())):
        found.append("compositor entry")
    if any(a.name == _OLD_AOV for v in scene.view_layers for a in v.aovs) or _parked_old(scene):
        found.append("AOV")
    if any(n.type == "OUTPUT_AOV" and n.aov_name == _OLD_AOV for m in _star_materials() for n in m.node_tree.nodes):
        found.append("material output")
    if _old_sets(scene):
        found.append("objects")
    return found


def _destination(scene, collection, armature):
    """Where an old set's objects go: the cue collection it was made from (the old name without the suffix) under
    `Effects`, else the old collection itself moves there, renamed. Returns (collection, moved whole)."""
    from ..effects import placer
    effects = placer.effects_collection(scene)
    stem = naming.strip_suffix(collection.name)
    if collection.get(_OLD_OWNER) is not None and stem.endswith(_OLD_SUFFIX):
        base = stem[:-len(_OLD_SUFFIX)]
        cue = next((c for c in [effects] + list(effects.children_recursive) if naming.strip_suffix(c.name) == base), None)
        if cue is not None:
            return cue, False
    else:
        base = "%s_%s" % (multi.character_of(armature) or armature.name, _OLD_SET)
    parent = next((c for c in [scene.collection] + list(scene.collection.children_recursive)
                   if collection.name in c.children), None)
    if parent is not None:
        parent.children.unlink(collection)
    effects.children.link(collection)
    collection.name = base
    return collection, True


def drop_old_route(scene, report=None):
    """Convert a scene made before the portals; every step writes one report line and it can run again. Returns the
    list of what was done.

    1. The old stars' AOV output goes and their material is marked as the star.
    2. The old buffs' meshes (and a hand-built set) move into the cue collections under `Effects`, keep their
       visibility, and get the portal.
    3. The compositor entry, the groups, the view layer, the AOV (and its record of a parked AOV), the root
       collection's entry in the list of excluded layers and the root collection itself go, unless something else
       still uses them."""
    done = []

    def say(text):
        done.append(text)
        if report is not None:
            report.note("blackhole: " + text)

    def warn(text):
        if report is not None:
            report.warn("blackhole", text)

    if not _old_parts(scene):
        return done
    for material in _star_materials():
        if _drop_old_output(material):
            material[SURFACE_MARK] = True
            say("%s is the star: its %s output is removed" % (material.name, _OLD_AOV))
    groups = None
    for collection in _old_sets(scene):
        objects = list(collection.all_objects)
        if not objects:
            continue
        armature = _owner(collection)
        if armature is None:
            warn("black hole: %s belongs to no character; left in %s" % (collection.name, _OLD_ROOT))
            continue
        target, whole = _destination(scene, collection, armature)
        if not whole:
            for obj in objects:
                for held in list(obj.users_collection):
                    held.objects.unlink(obj)
                target.objects.link(obj)
            if not collection.all_objects and not collection.children:
                bpy.data.collections.remove(collection)
        for obj in objects:
            for constraint in obj.constraints:
                if constraint.type == "COPY_ROTATION" and naming.strip_suffix(obj.name) == _OLD_PIVOT:
                    constraint.name = _FACING
        meshes = [o for o in objects if o.type == "MESH"]
        if groups is None:
            groups = view_push_groups(None, report)
        if groups is None:
            _wait(meshes, remember=True)
            say("%d old portal mesh(es) of %s moved to %s and hidden until the view-push groups are installed"
                % (len(meshes), armature.name, target.name))
        else:
            say("%d old portal mesh(es) of %s moved to %s: %s"
                % (len(meshes), armature.name, target.name, build_portals(scene, report, meshes, armature, groups)))
    _drop_scene_parts(scene, say, warn)
    return done


def _reads_layer(layer):
    for tree in [g for g in bpy.data.node_groups if g.bl_idname == "CompositorNodeTree"] + [
            s.compositing_node_group for s in bpy.data.scenes if getattr(s, "compositing_node_group", None) is not None]:
        if tree.name in _OLD_GROUPS:
            continue
        if any(n.bl_idname == "CompositorNodeRLayers" and n.layer == layer for n in tree.nodes):
            return tree.name
    return None


def _drop_scene_parts(scene, say, warn):
    import json
    from ..importer import compositor, finish
    entries = getattr(scene, "compositor_effects", None)
    for entry in [e for e in (entries or ()) if e.name == _OLD_ENTRY or
                  (e.node_group is not None and naming.same(e.node_group.name, _OLD_ENTRY))]:
        entries.remove(entry)
        say("compositor entry %s removed" % _OLD_ENTRY)
    for name in _OLD_GROUPS:
        group = next((g for g in bpy.data.node_groups if naming.strip_suffix(g.name) == name), None)
        if group is None:
            continue
        users = bpy.data.user_map(subset=[group]).get(group, set())
        if all(u is group or (isinstance(u, bpy.types.NodeTree) and naming.strip_suffix(u.name) in _OLD_GROUPS)
               for u in users):
            group.use_fake_user = False
            bpy.data.node_groups.remove(group)
            say("group %s removed" % name)
        else:
            warn("black hole: the group %s is still used elsewhere and was kept" % name)
    layer = scene.view_layers.get(_OLD_ROOT)
    if layer is not None:
        reader = _reads_layer(_OLD_ROOT)
        if reader is not None:
            warn("black hole: the %s view layer is kept: %s still reads it" % (_OLD_ROOT, reader))
        elif len(scene.view_layers) > 1:
            scene.view_layers.remove(layer)
            say("view layer %s removed" % _OLD_ROOT)
    for view_layer in scene.view_layers:
        gone = False
        for aov in [a for a in view_layer.aovs if a.name == _OLD_AOV]:
            view_layer.aovs.remove(aov)
            say("AOV %s of %s removed" % (aov.name, view_layer.name))
            gone = True
        if gone:
            view_layer.update_render_passes()
    held = compositor.parked(scene)
    changed = held.pop(_OLD_ROOT, None) is not None
    for aovs in held.values():
        changed = aovs.pop(_OLD_AOV, None) is not None or changed
    if changed:
        scene[compositor.PARKED_AOVS] = json.dumps({k: v for k, v in held.items() if v})
        say("the record of the parked %s AOV removed" % _OLD_AOV)
    excluded = scene.get(finish.MAIN_EXCLUDED)
    if excluded is not None and _OLD_ROOT in list(excluded):
        scene[finish.MAIN_EXCLUDED] = [n for n in excluded if n != _OLD_ROOT]
        say("%s taken out of the list of layers that exclude a character" % _OLD_ROOT)
    if compositor.has_input(scene, _OLD_SWITCH):
        compositor.set_input(scene, _OLD_SWITCH, 0.0)
        warn("the compositor still has an old black-hole input, set to off")
    root = _old_root(scene)
    if root is not None:
        if root.all_objects or root.children:
            warn("black hole: %s is not empty (%s) and was kept"
                 % (root.name, ", ".join(sorted(o.name for o in root.all_objects)[:6]) or "child collections"))
        else:
            for parent in [scene.collection] + list(scene.collection.children_recursive):
                if root.name in parent.children:
                    parent.children.unlink(root)
            bpy.data.collections.remove(root)
            say("collection %s removed" % _OLD_ROOT)
