"""The colour chain -- every effect between the main shader group and its end, in one order.

The order, whichever stage inserts first:

    main ▸ Final → NG_XingHen → NG_SecondEffect → character-specific → NG_SparkleEffect
                 → NG_FresnelRim → NG_ERim → NG_ELayerApply
                 → NG_Translucency ▸ Color (or the Material Output ▸ Surface)

Character-specific are `NG_HairFX_Final`, `NG_SPSkirtFX_Final`, `NG_StarrySkyFX_Final` and
`NG_MilkWay`.
The chain is followed from the main group's `Final`, member to member by each one's colour
output, and ends at the first node that is not a member. A new node goes after every member
ranked at or before it, so the stages can insert in any order and the result is the same.

Every main group has a colour `Final`, except the PBR monster core, whose colour leaves by `Emission`
(`MAIN_OUTPUTS`). Effects that read other main outputs (`Albedo`, `Normal`, ...) link those themselves; only
the colour runs through here.
"""

from . import naming, reroute

MAIN_OUTPUT = "Final"
# The PBR monster core has no `Final`: its colour leaves by `Emission` into
# `RT0 Floor`, and the Second sits between the two.
MAIN_OUTPUTS = {"NG_Shader_MonsterPBR": "Emission"}

# group -> (rank, colour input, colour output)
MEMBERS = {
    "NG_XingHen": (0, "Albedo", "Output"),
    "NG_SecondEffect": (1, "Final", "Final"),
    "NG_HairFX_Final": (2, "Final", "Color"),
    "NG_SPSkirtFX_Final": (2, "Final", "Color"),
    "NG_StarrySkyFX_Final": (2, "Final", "Color"),
    "NG_MilkWay": (2, "Final", "Color"),
    "NG_SparkleEffect": (3, "Final", "Color"),
    "NG_FresnelRim": (4, "Final", "Final"),
    # The controller E rim on monster Buff State copies: after the FresnelRim, before the E-layer apply and
    # NG_Translucency / RT0 Floor.
    "NG_ERim": (4.5, "Final", "Final"),
    # The E_ layer is applied last, just before NG_Translucency. It is inserted by
    # `fire_dissolve` itself (it carries Opacity and UseTranslucent too); being a member
    # makes later effects land before it and lets the node layout place its frame in the row.
    "NG_ELayerApply": (5, "Final", "Final"),
}


def member(node):
    """(rank, input, output) for a chain node, or None."""
    if node is None or node.type != "GROUP" or node.node_tree is None:
        return None
    return MEMBERS.get(naming.strip_suffix(node.node_tree.name))


def links_out(main):
    """The main group's colour output, or None when it has none."""
    if main is None:
        return None
    tree = getattr(main, "node_tree", None)
    name = MAIN_OUTPUTS.get(naming.strip_suffix(tree.name), MAIN_OUTPUT) if tree else MAIN_OUTPUT
    return main.outputs.get(name)


def insert(material, main, node):
    """Put `node` in the chain at its rank. False, and nothing changed, when it cannot be:
    the node is no member, or the main group's colour output is not linked."""
    found = member(node)
    socket = links_out(main)
    if found is None or socket is None or not socket.is_linked:
        return False
    rank, colour_in, colour_out = found
    if colour_in not in node.inputs or colour_out not in node.outputs:
        return False

    seen = set()
    while True:
        ahead = next((link.to_node for link in reroute.links_from(socket)
                      if member(link.to_node) is not None), None)
        if ahead is None or ahead.name in seen or member(ahead)[0] > rank:
            break
        seen.add(ahead.name)
        socket = ahead.outputs[member(ahead)[2]]

    tree = material.node_tree
    downstream = reroute.targets(socket)
    reroute.unlink_out(tree, socket)
    tree.links.new(socket, node.inputs[colour_in])
    for target in downstream:
        tree.links.new(node.outputs[colour_out], target)
    return True


def order(material, main):
    """The chain as it stands, for tests and reports: the member groups' names in order after `main` (main
    excluded), then the first node linked past the last member -- its group name, or its node type when it is not
    a group."""
    names = []
    socket = links_out(main)
    while socket is not None and socket.is_linked:
        ahead = next((link.to_node for link in reroute.links_from(socket)
                      if member(link.to_node) is not None), None)
        if ahead is None or naming.strip_suffix(ahead.node_tree.name) in names:
            ends = reroute.links_from(socket)
            end = ends[0].to_node if ends else None
            if end is not None:
                names.append(naming.strip_suffix(end.node_tree.name) if end.type == "GROUP"
                             and end.node_tree else end.type)
            break
        names.append(naming.strip_suffix(ahead.node_tree.name))
        socket = ahead.outputs[member(ahead)[2]]
    return names
