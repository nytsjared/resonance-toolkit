"""A row's `map.normal_only_switch` {image, node, input}: a material whose picture on `image` is a normal map in the game
(its description file says so) turns the group's `input` on (a material with only a normal map has its roughness set
to 0, as the game does); otherwise the input is turned off. Works on plain objects, so it is tested without Blender.
"""


def apply(material, spec, meta, is_normal):
    """Set the switch input from the picture's description (`meta`, a dict or None). Returns the value written, or None
    when the node or input is missing or already linked."""
    node = material.node_tree.nodes.get((spec or {}).get("node", ""))
    socket = node.inputs.get(spec.get("input", "")) if node is not None else None
    if socket is None or getattr(socket, "is_linked", False):
        return None
    value = bool(meta) and bool(is_normal(meta))
    socket.default_value = value
    return value
