"""Follow a material's links through the layout's own reroutes.

The material layout (`layout.py`) carries long links through reroutes at right angles. Those reroutes carry
`ROUTE`; every helper here steps through them, so a reader sees the node a link really comes from or goes
to. Any other reroute (one a template or a user made) is a node like any other and is never stepped through.
"""

from collections import namedtuple

ROUTE = "ww_layout_route"

# One link as a reader sees it: `link` is the real link that ends at `to_socket` (the one to remove).
Link = namedtuple("Link", "from_node from_socket to_node to_socket link")


def is_route(node):
    return node is not None and node.type == "REROUTE" and bool(node.get(ROUTE))


def source(socket):
    """The output that really feeds the input `socket`, or None (unlinked, or a route that ends nowhere)."""
    if socket is None or not socket.is_linked or not socket.links:
        return None
    link = socket.links[0]
    seen = set()
    while is_route(link.from_node):
        node = link.from_node
        if node.as_pointer() in seen or not node.inputs[0].links:
            return None
        seen.add(node.as_pointer())
        link = node.inputs[0].links[0]
    return link.from_socket


def source_node(socket):
    found = source(socket)
    return found.node if found is not None else None


def links_into(socket):
    """The input's links as readers see them (one, or none)."""
    found = source(socket)
    if found is None:
        return []
    return [Link(found.node, found, socket.node, socket, socket.links[0])]


def links_from(socket):
    """Every link that leaves the output `socket`, as readers see them: through routes, to the real inputs."""
    found, todo, seen = [], list(socket.links), set()
    while todo:
        link = todo.pop(0)
        node = link.to_node
        if is_route(node):
            if node.as_pointer() not in seen:
                seen.add(node.as_pointer())
                todo.extend(node.outputs[0].links)
            continue
        found.append(Link(socket.node, socket, node, link.to_socket, link))
    return found


def targets(socket):
    """The inputs the output `socket` really feeds."""
    return [link.to_socket for link in links_from(socket)]


def links(tree):
    """Every link of `tree` as readers see them: a route's own links are left out, the links it carries are
    whole. A route that ends nowhere carries nothing."""
    found = []
    for link in tree.links:
        if is_route(link.to_node) or not link.is_valid:
            continue
        if is_route(link.from_node):
            real = source(link.to_socket)
            if real is None:
                continue
            found.append(Link(real.node, real, link.to_node, link.to_socket, link))
        else:
            found.append(Link(link.from_node, link.from_socket, link.to_node, link.to_socket, link))
    return found


def unlink(tree, socket):
    """Remove every link into the input `socket` (directly or through routes) and any route left
    carrying nothing."""
    for link in list(socket.links):
        tree.links.remove(link)
    prune(tree)


def unlink_out(tree, socket):
    """Remove every link out of the output `socket` (its routes included)."""
    for link in list(socket.links):
        tree.links.remove(link)
    prune(tree)


def prune(tree):
    """Remove routes that carry nothing: no input, or no link onwards."""
    changed = True
    while changed:
        changed = False
        for node in [n for n in tree.nodes if is_route(n)]:
            if not node.inputs[0].links or not node.outputs[0].links:
                tree.nodes.remove(node)
                changed = True


def flatten(tree):
    """Replace every route with direct links (the layout's first step; also for a module that wants plain
    links). Returns how many routes went."""
    routes = [n for n in tree.nodes if is_route(n)]
    if not routes:
        return 0
    # Sockets kept by node and identifier: relinking a reroute can give it new sockets.
    pairs = [((link.from_node, link.from_socket.identifier), (link.to_node, link.to_socket.identifier))
             for link in links(tree) if is_route(link.link.from_node)]
    for node in routes:
        tree.nodes.remove(node)
    for (a, out), (b, into) in pairs:
        tree.links.new(next(s for s in a.outputs if s.identifier == out), next(s for s in b.inputs if s.identifier == into))
    return len(routes)
