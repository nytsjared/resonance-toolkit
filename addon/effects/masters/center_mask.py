"""The centre circle mask of the effect masters that have it (`M_VertexAnimation_Fog_MP`,
`M_AdvancedEffectAirWall_MP`): `NG_ES_CenterCircleMask` (compendium) between `NG_ES_MeshSelect` and
`Group > GlobalOpacity`, with the three `Opacity_Center*` values of the material. The group missing: reported, the mesh
is drawn without the mask.
"""

from ...core import naming, package, reroute
from ...shading import values
from .. import row_engine

RULE_CCM = "center_circle_mask"
CCM_GROUP, CCM_NODE, CCM_INSTALLER = "NG_ES_CenterCircleMask", "NG_ES_CenterCircleMask", package.OLDER_COMPENDIUM
CCM_SWITCH = "UseCenterCircleMask"
CCM_INPUTS = ("Opacity_CenterPower", "Opacity_CenterIntensity", "Opacity_CenterMaskInvert")
MESH_SELECT_GROUP, CCM_OUT, OPACITY = "NG_ES_MeshSelect", "GlobalOpacity Out", "GlobalOpacity"


def center_circle_mask(ctx, material, node, view, where):
    """`NG_ES_CenterCircleMask` between `NG_ES_MeshSelect` and `Group > GlobalOpacity`. Returns the node."""
    from . import refraction_mp
    group = refraction_mp.groups_named(ctx, (CCM_GROUP,)).get(CCM_GROUP)
    if group is None:
        row_engine.code(ctx, "warn", "center_circle_mask_missing", "%s: UseCenterCircleMask on, but %s is not in the "
                        "compendium (%s); drawn without the circle mask" % (where, CCM_GROUP, CCM_INSTALLER))
        return None
    socket = node.inputs.get(OPACITY)
    feed = reroute.source(socket)
    source = feed.node if feed is not None else None
    tree = getattr(source, "node_tree", None)
    if source is None or tree is None or naming.strip_suffix(tree.name) != MESH_SELECT_GROUP:
        row_engine.code(ctx, "warn", "center_circle_mask_missing", "%s: GlobalOpacity is not fed by %s in this "
                        "template; drawn without the circle mask" % (where, MESH_SELECT_GROUP))
        return None
    nodes, links = material.node_tree.nodes, material.node_tree.links
    made = nodes.new("ShaderNodeGroup")
    made.node_tree = group
    made.name = made.label = CCM_NODE
    made.parent = source.parent
    x, y = source.location
    made.location = (x + 260.0, y)
    links.new(feed, made.inputs["GlobalOpacity In"])
    links.new(made.outputs[CCM_OUT], socket)
    reroute.prune(material.node_tree)
    values.set_socket(made.inputs[CCM_SWITCH], True)
    for name in CCM_INPUTS:
        if name in made.inputs:
            values.set_socket(made.inputs[name], float(view.scalars.get(name) or 0.0))
    row_engine.code(ctx, "note", RULE_CCM, "%s: %s on (Power %s, Intensity %s, Invert %s), between %s and the "
                    "group's GlobalOpacity" % (where, CCM_GROUP, round(made.inputs["Opacity_CenterPower"].default_value, 4),
                                               round(made.inputs["Opacity_CenterIntensity"].default_value, 4),
                                               round(made.inputs["Opacity_CenterMaskInvert"].default_value, 4),
                                               MESH_SELECT_GROUP))
    return made
