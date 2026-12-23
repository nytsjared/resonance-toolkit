"""`M_SimpleEffect_MeshSelect_MP`: one mesh holds several variants (icons, bolt shapes), told apart by the red channel
of its vertex colour; each copy draws one of them.

The template carries an `NG_ES_MeshSelect` node on the opacity path, fed by the `Mesh Select COL0` Attribute node. It
keeps a vertex when its `COL0` red R lies in [s, s + 1 / Max_Mesh_Num], s = Mesh_Select x Dyn Mesh Select, and drops
the rest. Rule `mesh_select` of the map row:

* `UseMeshSelect` on, `Mesh_Select` and `Max_Mesh_Num` from the material instance chain, written on that node (the
  row's `force` reaches the main group only). The rest of the copy is the ordinary `NG_ES_Master` fill.
* `Dyn Mesh Select` is the renderer's DynamicMaterialParameter3.x at the material inputs' age, or 1 when the renderer
  leaves it unbound (the game's substitute). It goes on the node as an exact constant: a kept variant can sit exactly on
  the window's edge (R = s), which an interpolated attribute would miss by a hair. It sets the copy apart, so renderers
  that share a material instance and pick other variants get copies of their own. A value that changes over the
  particle's life is held at that age; the renderer's report line says so.
* Permutations not supported for this master (masked or opaque blend, `UseMaskTex`, `UseNoise`, `NoSceneColorTint`) are
  drawn with the placeholder.
* The importer's byte `COL0` reads back within 0.004 of the stored red, which keeps every variant of the reference
  meshes; it is used as it is.
"""

from ...core import naming
from .. import row_engine
from ...shading import values
from ...core import reroute

MASTER = "M_SimpleEffect_MeshSelect_MP"
RULE = "mesh_select"
NODE = "NG_ES_MeshSelect"
SWITCH, SELECT, COUNT = "UseMeshSelect", "Mesh_Select", "Max_Mesh_Num"
UNBOUND_SELECT = 1.0
UNDECODED_STATICS = ("UseMaskTex", "UseNoise", "NoSceneColorTint")
UNDECODED_BLENDS = ("BLEND_Masked", "BLEND_Opaque")
SELECT_PROPERTY = "ww_mesh_select"


def handles(master):
    return row_engine.has_rule(master, RULE)


def undecoded(info):
    """Why this material instance is a permutation not supported for the master, or None."""
    if info.blend in UNDECODED_BLENDS:
        return "%s blend" % info.blend
    on = [s for s in UNDECODED_STATICS if (getattr(info.json, "switches", {}) or {}).get(s)]
    return ", ".join(on) + " on" if on else None


def refuse(ctx, plan, mis):
    """A renderer drawing an undecoded permutation: the placeholder, reported. Returns True when refused."""
    for mi in mis:
        info = ctx.placer.materials.get(mi) if mi else None
        if info is None or not handles(info.master):
            continue
        why = undecoded(info)
        if why is None:
            continue
        from .. import placeholder
        reason = "%s is a permutation of %s that is not supported (%s)" % (info.name, info.master, why)
        placeholder.mark(plan, reason)
        row_engine.code(ctx, "warn", "permutation_not_decoded", "%s; drawn with the placeholder" % reason)
        return True
    return False


def particle_values(info, particle):
    """The renderer's particle values as the copy's signature sees them: the selection value stays (unbound: 1) for
    this master and is dropped for every other one."""
    from .. import niagara_values
    if particle is None:
        return None
    particle = dict(particle)
    if info is not None and handles(info.master):
        particle.setdefault(niagara_values.MESH_SELECT, UNBOUND_SELECT)
    else:
        particle.pop(niagara_values.MESH_SELECT, None)
    return particle


def split(particle):
    """(the particle values for the main group, the selection value or None)."""
    from .. import niagara_values
    if not particle or niagara_values.MESH_SELECT not in particle:
        return particle, None
    particle = dict(particle)
    return particle, particle.pop(niagara_values.MESH_SELECT)


def node_of(material):
    tree = material.node_tree
    return next((n for n in tree.nodes if n.type == "GROUP" and n.node_tree is not None
                 and naming.same(n.node_tree.name, NODE)), None) if tree is not None else None


def template_extra(material):
    """(nodes, links) the mesh-select install adds to a template copy: the group node, its `COL0` Attribute node and
    their frame; the opacity link it splits in two plus the vertex colour's link."""
    node = node_of(material)
    if node is None:
        return 0, 0
    tree = material.node_tree
    added = {node}
    added.update(link.from_node for socket in node.inputs for link in reroute.links_into(socket)
                 if link.from_node.type == "ATTRIBUTE")
    frame = node.parent
    if frame is not None and frame.type == "FRAME" and all(n in added for n in tree.nodes if n.parent == frame):
        added.add(frame)
    touching = sum(1 for link in reroute.links(tree) if link.from_node in added or link.to_node in added)
    return len(added), max(touching - 1, 0)


def after_images(ctx, material, info, view, where):
    """The switch and the material instance's two values on the template's node."""
    if not handles(info.master):
        return
    node = node_of(material)
    if node is None:
        row_engine.code(ctx, "warn", "mesh_select_node_missing", "%s: the template has no %s node, so every variant "
                        "of the mesh is drawn (install the compendium's mesh-select update)" % (where, NODE))
        return
    written = {SWITCH: True}
    for name in (SELECT, COUNT):
        value = view.scalars.get(name)
        if value is None:
            row_engine.code(ctx, "warn", "mesh_select_value_missing", "%s: no %s in the material chain, so %s keeps "
                            "the node's %s" % (where, name, name, round(float(node.inputs[name].default_value), 4)))
            continue
        written[name] = float(value)
    for name, value in written.items():
        socket = node.inputs.get(name)
        if socket is not None and not socket.is_linked:
            values.set_socket(socket, value)
    count = written.get(COUNT)
    if count is not None and count not in (5.0, 16.0):
        row_engine.code(ctx, "note", "mesh_select_window_unverified", "%s: %s %g -- the window width 1/%g is checked "
                        "against the game for 5 and 16 variants only" % (where, COUNT, count, count))


def write(ctx, material, info, select, where):
    """`Dyn Mesh Select` on the node: the renderer's value, or 1 when it has none."""
    if info is None or not handles(info.master):
        return
    node = node_of(material)
    socket = node.inputs.get("Dyn Mesh Select") if node is not None else None
    if socket is None or socket.is_linked:
        return
    value = UNBOUND_SELECT if select is None else float(select)
    socket.default_value = value
    material[SELECT_PROPERTY] = value
    ctx.report.note("effect: %s keeps the variants with vertex red in [%s, %s + 1/%s] (Dyn Mesh Select %s%s)" % (
        where, round(value * float(node.inputs[SELECT].default_value), 6),
        round(value * float(node.inputs[SELECT].default_value), 6), round(float(node.inputs[COUNT].default_value), 4),
        round(value, 6), "" if select is not None else ", unbound"))
