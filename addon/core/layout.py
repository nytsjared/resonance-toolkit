"""Lay out a material's top level so a user can read it.

Every effect stage drops its nodes at a fixed offset from the main group, and the effect rows paste
their groups into an effect material wherever there is room, so a material soon reads as a heap.
Run Setup runs only the light pass (`run`, `arrange`): the colour chain spaced out left to right after the
main group in every character material, nothing else moved. The full pass (`tidy`) lays the whole top level out
again; nothing calls it during setup or Import Effects, since it costs seconds per character and more per clip.

* **Blocks.** Every top-level frame is one block and keeps its own inside arrangement; every node
  outside a frame is a block of its own.
* **Frames.** An effect group outside a frame gets one, labelled in plain words ("Starry Sky",
  "Tacet Mark"); each image texture outside a frame gets a small frame of its own, coloured by its
  role (Base Color red, Normal Map blue, FTM purple, ID Texture orange).
* **Columns, left to right.** The main group stays where it is. A block sits one column before
  the first block it feeds, and a block nothing reads (the Material Output) one column after the
  last block that feeds it, so every link runs left to right. The colour chain (`chain.py`) comes
  out as one row after the main group, in chain order.
* **Rows.** In each column a block is set level with the sockets it connects to, then pushed
  down just enough to clear the block above. Columns left of the main group are right-aligned,
  the others left-aligned. Everything lands on a 20-unit grid.

* **Long links.** A link that skips a column, or falls far to the next one, runs through reroutes
  at right angles: out to a vertical run in the gap after its column, along a horizontal lane kept
  clear of the blocks it passes, down a vertical run in the gap before its target's column. The
  links of one output share one run. These reroutes carry `reroute.ROUTE`, and modules that follow
  a material's links read them through `reroute.py`, which steps through them; each layout pass
  first turns them back into direct links.

Only positions, frames and these reroutes change: no link's ends, no value, no name. A material
whose blocks feed each other in a loop is left as it is.

Sizes: headless Blender reports `dimensions` 0 for a node that was never drawn, and so does a
freshly made one in the UI, so the height is estimated from what the node shows (sockets, vector
fields, panels, an image node's settings); `dimensions` is used when it is larger.
"""

import bpy

from . import chain, naming, reroute

GAP = 120           # between columns of the old chain layout; still used by modules that place below everything
COLUMN_GAP = 100    # between columns
DROP = 300          # a link to the next column falling further than this gets corners
TRACK = 12          # between parallel vertical runs in a gap between columns
TRACK_PAD = 24      # a column's edge to the nearest vertical run
LANE = 20           # between parallel horizontal runs
LANE_PAD = 20       # a block's edge to the nearest horizontal run
ROUTE_ALL = False   # tests: carry every link between blocks through reroutes
ROW_GAP = 40        # between blocks in one column
GRID = 20
FRAME_MARGIN = 40   # a frame's border around its nodes, plus its label
ROW = 22            # one socket row
HEADER = 36
GROUP_SELECTOR = 26
IMAGE_SETTINGS = 8 * ROW     # image, interpolation, projection, extension, source, colour space, alpha
VECTOR_TYPES = ("VECTOR", "ROTATION")

# Plain labels for the frames around effect groups; a group not listed is named from its own name.
EFFECT_LABELS = {
    "NG_XingHen": "Tacet Mark",
    "NG_SecondEffect": "Second Effect",
    "NG_StarrySkyFX_Final": "Starry Sky",
    "NG_HairFX_Final": "Hair Effect",
    "NG_SPSkirtFX_Final": "Skirt Effect",
    "NG_MilkWay": "Milky Way",
    "NG_SparkleEffect": "Sparkle",
    "NG_FresnelRim": "Rim Effect",
    "NG_ERim": "Rim Light",
    "NG_ELayerApply": "Effect Layer",
    "NG_Translucency": "Translucency",
    "NG_AOVs": "Render Passes",
    "WW_SceneColors": "Scene Colors",
    "NG_FaceAniAtlasUV": "Face Animation UV",
}
# Image roles, by the start of the image node's label: (frame label, colour).
TEXTURE_ROLES = (
    (("main color", "base color", "basecolor", "albedo"), "Base Color", (0.45, 0.12, 0.12)),
    (("normal",), "Normal Map", (0.12, 0.2, 0.45)),
    (("ftm",), "FTM", (0.32, 0.15, 0.42)),
    (("id", "rgid"), "ID Texture", (0.5, 0.28, 0.08)),
)
OTHER_TEXTURE = (0.24, 0.24, 0.24)
# On every frame this layout makes, so a reader can tell them from the template's own frames.
LAYOUT_FRAME = "ww_layout_frame"
EFFECT_FRAME = (0.2, 0.3, 0.22)


# ------------------------------------------------------------------------------- geometry

def location(node):
    return tuple(getattr(node, "location_absolute", node.location))


def set_location(node, x, y):
    if hasattr(node, "location_absolute"):
        node.location_absolute = (x, y)
    else:
        node.location = (x, y)


def move(node, dx, dy):
    """Move a node, or every node in a frame, by (dx, dy)."""
    targets = [node] if node.type != "FRAME" else members(node)
    for target in targets:
        x, y = location(target)
        set_location(target, x + dx, y + dy)


def members(frame):
    """Every non-frame node inside `frame`, nested frames included."""
    found = []
    for node in frame.id_data.nodes:
        parent = node.parent
        while parent is not None and parent != frame:
            parent = parent.parent
        if parent == frame and node.type != "FRAME":
            found.append(node)
    return found


def root(node):
    while node.parent is not None:
        node = node.parent
    return node


def input_rows(socket):
    """Rows an input takes: an unlinked vector shows its three fields under its name."""
    if socket.is_linked or socket.hide_value or socket.type not in VECTOR_TYPES:
        return 1
    return 4


def group_rows(node):
    """{socket: row offset}, and the rows in all, of a group node drawn from its interface, panel by panel: a
    panel's outputs first, then its inputs and sub-panels in their order, a panel one header row; a closed panel (the
    node's own state, else the interface's default) hides its sockets, whose links meet its header. None when the
    node has no interface to read."""
    tree = getattr(node, "node_tree", None)
    if node.type != "GROUP" or tree is None:
        return None
    sockets = {("OUTPUT", s.identifier): s for s in node.outputs}
    sockets.update({("INPUT", s.identifier): s for s in node.inputs})
    items = list(tree.interface.items_tree)

    # The node's own panel states (a panel the user opened or closed), else the interface's default.
    states = {p.identifier: p.is_collapsed for p in getattr(node, "panel_states", ())}

    def shut(panel):
        uid = getattr(panel, "persistent_uid", None)
        return states[uid] if uid in states else getattr(panel, "default_closed", False)

    pointers = {item.as_pointer() for item in items}
    children = {}
    for item in items:
        parent = getattr(item, "parent", None)
        key = parent.as_pointer() if parent is not None and parent.as_pointer() in pointers else None
        children.setdefault(key, []).append(item)
    offsets, count = {}, [0]

    def walk(key, header):
        """One panel (or the root): its outputs first, then its inputs and sub-panels, in their order."""
        mine = children.get(key, [])
        ordered = [i for i in mine if i.item_type == "SOCKET" and i.in_out == "OUTPUT"]
        ordered += [i for i in mine if i not in ordered]
        for item in ordered:
            if item.item_type == "PANEL":
                if header is not None:          # inside a closed panel: everything meets its header
                    walk(item.as_pointer(), header)
                    continue
                row = count[0]
                count[0] += 1
                walk(item.as_pointer(), row if shut(item) else None)
                continue
            socket = sockets.get((item.in_out, item.identifier))
            if socket is None or not socket.enabled or socket.hide:
                continue
            if header is not None:
                offsets[socket.as_pointer()] = header
                continue
            offsets[socket.as_pointer()] = count[0]
            count[0] += 1 if socket.is_output else input_rows(socket)

    walk(None, None)
    rows = count[0]
    return offsets, rows


def estimated_height(node):
    found = group_rows(node)
    if found is not None:
        return HEADER + GROUP_SELECTOR + found[1] * ROW
    rows = sum(1 for s in node.outputs if s.enabled and not s.hide)
    rows += sum(input_rows(s) for s in node.inputs if s.enabled and not s.hide)
    height = HEADER + rows * ROW
    if node.type == "TEX_IMAGE":
        height += IMAGE_SETTINGS
    if node.type == "UVMAP":
        height += 2 * ROW            # the UV map field and From Instancer
    if node.type == "MIX":
        height += 2 * ROW + (ROW if node.data_type == "RGBA" else 0)    # data type, clamp, blend mode
    if node.type == "ATTRIBUTE":
        height += 2 * ROW            # the attribute type and its name
    if node.type in ("VALUE", "RGB"):
        height += ROW if node.type == "VALUE" else 8 * ROW              # the value field, the colour wheel
    return height


def size(node):
    width, height = node.width, estimated_height(node)
    drawn = getattr(node, "dimensions", None)
    if drawn is not None and drawn[1] > 0:
        scale = bpy.context.preferences.system.ui_scale or 1.0
        width = max(width, drawn[0] / scale)
        height = max(height, drawn[1] / scale)
    return width, height


def box(node):
    """(left, top, right, bottom) of a node, or of a frame around its members."""
    if node.type == "REROUTE":
        x, y = location(node)
        return x - 8, y + 8, x + 8, y - 8
    if node.type != "FRAME":
        x, y = location(node)
        w, h = size(node)
        return x, y, x + w, y - h
    boxes = [box(n) for n in members(node)]
    if not boxes:
        x, y = location(node)
        return x, y, x, y
    return (min(b[0] for b in boxes) - FRAME_MARGIN, max(b[1] for b in boxes) + FRAME_MARGIN,
            max(b[2] for b in boxes) + FRAME_MARGIN, min(b[3] for b in boxes) - FRAME_MARGIN)


def place(block, left, top):
    l, t, _r, _b = box(block)
    move(block, left - l, top - t)


def snap(value):
    return round(value / GRID) * GRID


def socket_offset(node, socket):
    """How far below the node's top a socket is drawn, roughly: outputs first, then the inputs."""
    found = group_rows(node)
    if found is not None:
        return HEADER + GROUP_SELECTOR + found[0].get(socket.as_pointer(), 0) * ROW + ROW / 2
    top = HEADER
    shown = [s for s in node.outputs if s.enabled and not s.hide]
    if not socket.is_output:
        top += len(shown) * ROW + (IMAGE_SETTINGS if node.type == "TEX_IMAGE" else 0)
        rows = 0
        for other in (s for s in node.inputs if s.enabled and not s.hide):
            if other == socket:
                return top + rows * ROW + ROW / 2
            rows += input_rows(other)
        return top
    for index, other in enumerate(shown):
        if other == socket:
            return top + index * ROW + ROW / 2
    return top


# ---------------------------------------------------------------------------------- chain

def main_of(material):
    """The node whose `Final` starts the colour chain, or None."""
    for node in material.node_tree.nodes:
        socket = chain.links_out(node) if node.type == "GROUP" else None
        if socket is None or chain.member(node) is not None:
            continue
        if any(chain.member(link.to_node) is not None for link in reroute.links_from(socket)):
            return node
    return None


def chain_nodes(main):
    found = []
    socket = chain.links_out(main)
    while socket is not None and socket.is_linked:
        ahead = next((link.to_node for link in reroute.links_from(socket)
                      if chain.member(link.to_node) is not None), None)
        if ahead is None or ahead in found:
            break
        found.append(ahead)
        socket = ahead.outputs[chain.member(ahead)[2]]
    return found


def anchor_of(material):
    """The node the layout keeps in place: the chain's main group, else the top-level group node with
    the most links (an effect material's master), else None."""
    tree = material.node_tree
    main = main_of(material)
    if main is not None:
        return main
    best, most = None, 0
    for node in tree.nodes:
        if node.type != "GROUP" or node.parent is not None:
            continue
        count = sum(len(reroute.links_into(s)) for s in node.inputs)
        count += sum(len(reroute.links_from(s)) for s in node.outputs)
        if count > most:
            best, most = node, count
    return best


# --------------------------------------------------------------------------------- frames

def plain_label(group_name):
    """A frame label for a group without one in EFFECT_LABELS: its name without the prefix and
    suffixes, the words split ("NG_ES_PolarUV" -> "Polar UV")."""
    name = naming.strip_suffix(group_name)
    for prefix in ("NG_ES_", "NG_", "WW_", "GN_"):
        if name.startswith(prefix):
            name = name[len(prefix):]
            break
    for suffix in ("FX_Final", "_Final"):
        if name.endswith(suffix):
            name = name[:-len(suffix)]
    words, word = [], ""
    for i, char in enumerate(name):
        if char == "_":
            if word:
                words.append(word)
            word = ""
            continue
        nxt = name[i + 1] if i + 1 < len(name) else ""
        if word and char.isupper() and (word[-1].islower() or (nxt and nxt.islower())):
            words.append(word)
            word = ""
        word += char
    if word:
        words.append(word)
    return " ".join(words) or name


def texture_role(node):
    text = (node.label or node.name).strip().lower()
    for starts, label, colour in TEXTURE_ROLES:
        for start in starts:
            if text == start or text.startswith(start + " ") or text.startswith(start + "("):
                return label, colour
    head = (node.label or node.name).split(" (")[0].strip()
    return head, OTHER_TEXTURE


def wrap(tree, nodes, label, colour):
    """Put top-level nodes in a new frame of their own, where they stand."""
    nodes = nodes if isinstance(nodes, (list, tuple)) else [nodes]
    spots = [location(node) for node in nodes]
    frame = tree.nodes.new("NodeFrame")
    frame.label = label
    frame.use_custom_color = True
    frame.color = colour
    frame.label_size = 16
    frame[LAYOUT_FRAME] = True
    for node, (x, y) in zip(nodes, spots):
        node.parent = frame
        set_location(node, x, y)
    return frame


def zone_nodes(tree, start):
    """A zone (a closure zone) from its input node: the input, its paired output and every node on a path
    between them. None when it has no paired output."""
    end = getattr(start, "paired_output", None)
    if end is None:
        return None
    ahead, todo = set(), [start]
    while todo:
        node = todo.pop()
        if node in ahead or node == end:
            continue
        ahead.add(node)
        todo.extend(link.to_node for socket in node.outputs for link in socket.links)
    behind, todo = set(), [end]
    while todo:
        node = todo.pop()
        if node in behind or node == start:
            continue
        behind.add(node)
        todo.extend(link.from_node for socket in node.inputs for link in socket.links)
    inside = [n for n in tree.nodes if n in ahead and n in behind]
    return [start] + inside + [end]


def zone_label(end):
    text = (end.label or end.name).replace(" Closure", "").replace("Closure", "").strip()
    return plain_label(text) if text else "Closure"


def add_frames(material, anchor):
    """A frame around each top-level effect group and image texture; returns how many were made."""
    tree = material.node_tree
    made = 0
    # A zone outside a frame moves as one block, so its input stays left of its output.
    for node in list(tree.nodes):
        zone = zone_nodes(tree, node) if node.parent is None else None
        if zone and all(n.parent is None for n in zone) and anchor not in zone:
            wrap(tree, zone, zone_label(zone[-1]), EFFECT_FRAME)
            made += 1
    for node in list(tree.nodes):
        if node.parent is not None or node == anchor:
            continue
        if node.type == "GROUP" and node.node_tree is not None:
            name = naming.strip_suffix(node.node_tree.name)
            wrap(tree, node, EFFECT_LABELS.get(name) or plain_label(name), EFFECT_FRAME)
            made += 1
        elif node.type == "TEX_IMAGE":
            label, colour = texture_role(node)
            wrap(tree, node, label, colour)
            made += 1
    return made


# --------------------------------------------------------------------------------- layout

def blocks_and_links(tree):
    """The top-level blocks, and {(from block, to block): [(from socket, to socket)]}."""
    blocks = [n for n in tree.nodes if n.parent is None]
    edges = {}
    for link in tree.links:
        if not link.is_valid:
            continue
        a, b = root(link.from_node), root(link.to_node)
        if a == b:
            continue
        edges.setdefault((a, b), []).append((link.from_node, link.from_socket, link.to_node, link.to_socket))
    return blocks, edges


def columns(blocks, edges):
    """{block: column}, sources as late as possible, sinks as early as possible; None on a loop."""
    succ = {b: set() for b in blocks}
    pred = {b: set() for b in blocks}
    for a, b in edges:
        succ[a].add(b)
        pred[b].add(a)
    order, waiting = [], {b: len(pred[b]) for b in blocks}
    ready = sorted([b for b in blocks if waiting[b] == 0], key=lambda n: n.name)
    while ready:
        block = ready.pop(0)
        order.append(block)
        for nxt in sorted(succ[block], key=lambda n: n.name):
            waiting[nxt] -= 1
            if waiting[nxt] == 0:
                ready.append(nxt)
    if len(order) != len(blocks):
        return None, succ, pred
    rank = {}
    for block in order:
        rank[block] = max((rank[p] + 1 for p in pred[block]), default=0)
    for block in reversed(order):
        if succ[block]:
            rank[block] = min(rank[s] for s in succ[block]) - 1
    return rank, succ, pred


def tidy(material):
    """Lay out one material's top level. Returns the number of blocks laid out (0: left as it was)."""
    tree = getattr(material, "node_tree", None)
    if tree is None:
        return 0
    reroute.flatten(tree)               # the last pass's reroutes: direct links again
    anchor = anchor_of(material)
    if anchor is None:
        return 0
    anchor = root(anchor)
    blocks, edges = blocks_and_links(tree)
    if len(blocks) < 2 or columns(blocks, edges)[0] is None:
        return 0
    add_frames(material, anchor)
    blocks, edges = blocks_and_links(tree)
    rank, succ, pred = columns(blocks, edges)
    if rank is None:
        return 0
    # Blocks with no link at all go under the rest: an output node (an AOV output) in the last
    # column, anything else in the column just before the main group.
    linked = {b for pair in edges for b in pair}
    last = max((rank[b] for b in linked), default=rank[anchor])
    for block in blocks:
        if block not in linked and block != anchor:
            output = block.type != "FRAME" and not block.outputs and block.type != "REROUTE"
            rank[block] = max(last, rank[anchor] + 1) if output else rank[anchor] - 1
    home = rank[anchor]
    # The main group's column is its own: a block that would share it (it feeds the chain without
    # reading the main group) gets a column between the main group and the chain.
    shared = [b for b in blocks if b != anchor and rank[b] == home]
    if shared:
        for block in blocks:
            if rank[block] > home:
                rank[block] += 1
        for block in shared:
            rank[block] = home + 1
    by_column = {}
    for block in blocks:
        by_column.setdefault(rank[block], []).append(block)
    sizes = {b: box(b) for b in blocks}
    width = {r: max(sizes[b][2] - sizes[b][0] for b in bs) for r, bs in by_column.items()}

    left, top, _right, _bottom = sizes[anchor]
    left, top = snap(left), snap(top)
    place(anchor, left, top)
    x = {home: left}
    for r in sorted(c for c in by_column if c > home):
        before = max(c for c in x if c < r)
        x[r] = snap(x[before] + width[before] + COLUMN_GAP)
    for r in sorted((c for c in by_column if c < home), reverse=True):
        after = min(c for c in x if c > r)
        x[r] = snap(x[after] - COLUMN_GAP - width[r])

    placed = {anchor}
    fans = set()                        # blocks that feed three blocks or more: last in their column

    def wanted(block, neighbours, outgoing):
        """Where `block`'s top goes to sit level with the sockets it shares with placed blocks."""
        heights = []
        for other in neighbours:
            if other not in placed:
                continue
            pairs = edges.get((block, other) if outgoing else (other, block), ())
            for from_node, from_socket, to_node, to_socket in pairs:
                mine, mine_socket = (from_node, from_socket) if outgoing else (to_node, to_socket)
                theirs, their_socket = (to_node, to_socket) if outgoing else (from_node, from_socket)
                their_y = location(theirs)[1] - socket_offset(theirs, their_socket)
                my_drop = (location(mine)[1] - box(block)[1]) - socket_offset(mine, mine_socket)
                heights.append(their_y - my_drop)
        if not heights:
            return None
        # A block right of the main group meets its highest input (the colour chain runs along the top); one on the
        # left sits in the middle of what it feeds, or, when it feeds three blocks or more (its links share one run),
        # level with the lowest, under the blocks that feed one each.
        if not outgoing:
            return max(heights)
        if sum(1 for other in neighbours if other in placed and edges.get((block, other))) >= 3:
            fans.add(block)
            return min(heights)
        return sum(heights) / len(heights)

    def stack(column, outgoing_first):
        bs = [b for b in by_column[column] if b not in placed]
        wants = {}
        later = [c for c in by_column if c > column]
        following = min(later) if later else None
        for block in bs:
            # Left of the main group a block sits by what it feeds in the next column; one that only feeds
            # further on goes under them (its links run through reroutes, wherever it sits).
            near = {s for s in succ[block] if rank[s] == following}
            want = wanted(block, near, True) if outgoing_first else None
            if outgoing_first and want is None and not near and succ[block]:
                wants[block] = None
                continue
            if want is None:
                want = wanted(block, pred[block], False)
            if want is None and not outgoing_first:
                want = wanted(block, succ[block], True)
            wants[block] = want
        known = [b for b in bs if wants[b] is not None]
        unknown = [b for b in bs if wants[b] is None]
        known.sort(key=lambda b: (b in fans, -wants[b], b.name))
        unknown.sort(key=lambda b: b.name)
        floor = None
        for block in known + unknown:
            l, t, r, b = box(block)
            want = wants[block] if wants[block] is not None else (floor if floor is not None else top)
            y = snap(want) if floor is None else min(snap(want), floor)
            w = r - l
            column_left = x[column] + (width[column] - w if column < home else 0)
            place(block, snap(column_left), y)
            placed.add(block)
            floor = snap(box(block)[3] - ROW_GAP)
            if floor > box(block)[3] - ROW_GAP:
                floor -= GRID

    for column in sorted(c for c in by_column if c > home):
        stack(column, outgoing_first=False)
    for column in sorted((c for c in by_column if c < home), reverse=True):
        stack(column, outgoing_first=True)
    if by_column.get(home) and len(by_column[home]) > 1:
        # Other blocks in the main group's column (none usually) go under it.
        floor = snap(box(anchor)[3] - ROW_GAP)
        for block in sorted(by_column[home], key=lambda b: b.name):
            if block == anchor:
                continue
            place(block, x[home], floor)
            floor = snap(box(block)[3] - ROW_GAP)
            if floor > box(block)[3] - ROW_GAP:
                floor -= GRID
    route(tree, blocks, rank, home)
    return len(blocks)


# --------------------------------------------------------------------------------- routes

def socket_y(socket):
    node = socket.node
    return location(node)[1] - socket_offset(node, socket)


def columns_of(blocks, rank):
    """[(column, left, right)] left to right, from where the blocks now stand."""
    found = {}
    for block in blocks:
        l, _t, r, _b = box(block)
        c = rank[block]
        if c in found:
            found[c] = (min(found[c][0], l), max(found[c][1], r))
        else:
            found[c] = (l, r)
    return [(c,) + found[c] for c in sorted(found)]


def lane_free(y, x0, x1, obstacles, lanes):
    for l, t, r, b in obstacles:
        if l < x1 and x0 < r and b - LANE_PAD < y < t + LANE_PAD:
            return False
    for ly, lx0, lx1 in lanes:
        if lx0 < x1 and x0 < lx1 and abs(ly - y) < LANE:
            return False
    return True


def pick_lane(want, x0, x1, obstacles, lanes):
    """The free height nearest `want` for a horizontal run from x0 to x1."""
    crossing = [o for o in obstacles if o[0] < x1 and x0 < o[2]]
    tries = [snap(want)]
    for _l, t, _r, b in crossing:
        tries += [snap(t + LANE_PAD), snap(b - LANE_PAD)]
    tries.sort(key=lambda y: (abs(y - want), -y))
    for y in tries:
        for step in range(40):
            for candidate in ((y + step * LANE, y - step * LANE) if step else (y,)):
                if lane_free(candidate, x0, x1, crossing, lanes):
                    return candidate
    top = max((o[1] for o in crossing), default=want)
    return snap(top + LANE_PAD + LANE * (len(lanes) + 1))


def route(tree, blocks, rank, home):
    """Carry the long links between blocks through reroutes at right angles (see the module text).
    Returns how many reroutes were made."""
    cols = columns_of(blocks, rank)
    index = {c: i for i, (c, _l, _r) in enumerate(cols)}
    found = {}                          # output socket -> [(to socket, target column index, source column)]
    for link in list(tree.links):
        if not link.is_valid or link.is_muted or link.to_socket.is_multi_input:
            continue
        a, b = root(link.from_node), root(link.to_node)
        if a == b or a not in rank or b not in rank:
            continue
        ca, cb = index[rank[a]], index[rank[b]]
        if cb <= ca:
            continue
        drop = abs(socket_y(link.from_socket) - socket_y(link.to_socket))
        if cb == ca + 1 and drop <= DROP and not ROUTE_ALL:
            continue
        found.setdefault(key(link.from_socket), []).append((key(link.to_socket), cb, rank[a],
                                                             socket_y(link.to_socket)))
    # An output with one long link takes all its links to later columns along the same run (one trunk, no fan).
    for out in list(found):
        known = {t[0] for t in found[out]}
        for link in sock(out).links:
            b = root(link.to_node)
            if (key(link.to_socket) in known or not link.is_valid or link.is_muted
                    or link.to_socket.is_multi_input or b not in rank):
                continue
            cb = index[rank[b]]
            if cb > index[found[out][0][2]]:
                found[out].append((key(link.to_socket), cb, found[out][0][2], socket_y(link.to_socket)))
    if not found:
        return 0

    # One vertical run per output in the gap after its column, and one per (output, target column) in the gap
    # before the target's column: the tracks of a gap. A gap that needs more tracks than fit is widened.
    plans = []
    for out, targets in found.items():
        ca = index[targets[0][2]]
        plans.append({"out": out, "ca": ca, "sy": socket_y(sock(out)), "targets": targets,
                      "far": [t for t in targets if t[1] > ca + 1],
                      "near": [t for t in targets if t[1] == ca + 1]})
    tracks = {}                         # gap index -> [(kind, plan, target column, height)]
    for plan in plans:
        ys = [t[3] for t in plan["targets"]]
        plan["up"] = sum(ys) / len(ys) > plan["sy"]
        tracks.setdefault(plan["ca"], []).append(("out", plan, None, plan["sy"]))
        for cb in sorted({t[1] for t in plan["far"]}):
            ty = max(t[3] for t in plan["far"] if t[1] == cb)
            tracks.setdefault(cb - 1, []).append(("in", plan, cb, ty))
    for gap, entries in tracks.items():
        outs = [e for e in entries if e[0] == "out"]
        ins = [e for e in entries if e[0] == "in"]
        outs.sort(key=lambda e: -e[3] if e[1]["up"] else e[3])
        ins.sort(key=lambda e: e[3])
        tracks[gap] = outs + ins
    home_index = index.get(home, 0)
    for gap in sorted(tracks):
        if gap + 1 >= len(cols):
            continue
        room = cols[gap + 1][1] - cols[gap][2]
        need = 2 * TRACK_PAD + (len(tracks[gap]) - 1) * TRACK
        if need <= room:
            continue
        extra = snap(need - room + GRID / 2)
        for block in blocks:
            i = index[rank[block]]
            if gap >= home_index and i > gap:
                move(block, extra, 0)
            elif gap < home_index and i <= gap:
                move(block, -extra, 0)
        cols = columns_of(blocks, rank)
    track_x = {}
    for gap, entries in tracks.items():
        if gap + 1 >= len(cols):
            continue
        left, right = cols[gap][2], cols[gap + 1][1]
        span = (len(entries) - 1) * TRACK
        start = snap((left + right) / 2 - span / 2)
        start = min(max(start, left + TRACK_PAD), right - TRACK_PAD - span)
        for i, (kind, plan, cb, _y) in enumerate(entries):
            track_x[(gap, kind, id(plan), cb)] = start + i * TRACK

    obstacles_in = {i: [box(b) for b in blocks if index[rank[b]] == i] for i in range(len(cols))}
    lanes = []
    made = 0
    plans.sort(key=lambda p: (p["ca"], -p["sy"]))
    for plan in plans:
        ca, sy, out = plan["ca"], plan["sy"], plan["out"]
        xa = track_x.get((ca, "out", id(plan), None))
        if xa is None:
            continue
        paths = [(to_key, [(xa, sy), (xa, ty)]) for to_key, _cb, _c, ty in plan["near"]]
        if plan["far"]:
            last = max(t[1] for t in plan["far"])
            xs = {cb: track_x.get((cb - 1, "in", id(plan), cb)) for cb in {t[1] for t in plan["far"]}}
            if any(v is None for v in xs.values()):
                continue
            obstacles = [o for i in range(ca + 1, last) for o in obstacles_in[i]]
            want = sum(t[3] for t in plan["far"]) / len(plan["far"])
            lane = pick_lane(want, xa, max(xs.values()), obstacles, lanes)
            lanes.append((lane, xa, max(xs.values())))
            for to_key, cb, _c, ty in plan["far"]:
                paths.append((to_key, [(xa, sy), (xa, lane), (xs[cb], lane), (xs[cb], ty)]))
        made += build_routes(tree, out, paths)
    return made


def key(socket):
    """A socket kept by its node and identifier: linking into a reroute can change its socket type, and Blender
    then makes new sockets, so a socket held from before would point elsewhere."""
    return socket.node, socket.identifier, socket.is_output


def sock(found):
    node, identifier, is_output = found
    return next(s for s in (node.outputs if is_output else node.inputs) if s.identifier == identifier)


def snap_half(v):
    return round(v / (GRID / 2)) * (GRID / 2)


def build_routes(tree, out, paths):
    """Reroutes for one output's paths, shared where the paths run together."""
    top = {"kids": {}, "ends": [], "pt": None}
    for to_socket, points in paths:
        node, prev = top, None
        for p in points:
            p = (snap_half(p[0]), snap_half(p[1]))
            if p == prev:
                continue
            node = node["kids"].setdefault(p, {"kids": {}, "ends": [], "pt": p})
            prev = p
        node["ends"].append(to_socket)

    def direction(a, b):
        if a[0] == b[0] and a[1] != b[1]:
            return (0, 1 if b[1] > a[1] else -1)
        if a[1] == b[1] and a[0] != b[0]:
            return (1 if b[0] > a[0] else -1, 0)
        return None

    def merge(into, other):
        into["ends"] += other["ends"]
        for p, kid in other["kids"].items():
            if p in into["kids"]:
                merge(into["kids"][p], kid)
            else:
                into["kids"][p] = kid

    def line_up(node):
        """Kids on one straight line from this point hang one behind the other, nearest first."""
        a = node["pt"]
        groups = {}
        for p in node["kids"]:
            d = direction(a, p) if a is not None else None
            if d is not None:
                groups.setdefault(d, []).append(p)
        for ps in groups.values():
            if len(ps) < 2:
                continue
            ps.sort(key=lambda p: abs(p[0] - a[0]) + abs(p[1] - a[1]))
            prev = node["kids"][ps[0]]
            for p in ps[1:]:
                kid = node["kids"].pop(p)
                if p in prev["kids"]:
                    merge(prev["kids"][p], kid)
                else:
                    prev["kids"][p] = kid
                prev = prev["kids"][p]
        for kid in node["kids"].values():
            line_up(kid)

    def squash(node):
        """A point with one way on and nothing ending there goes when it lies on a straight line."""
        for p in list(node["kids"]):
            kid = node["kids"][p]
            while (node["pt"] is not None and not kid["ends"] and len(kid["kids"]) == 1):
                (q, grand), = kid["kids"].items()
                if direction(node["pt"], p) is None or direction(node["pt"], p) != direction(p, q):
                    break
                del node["kids"][p]
                node["kids"][q] = grand
                p, kid = q, grand
            squash(kid)

    line_up(top)
    squash(top)
    made = [0]

    def build(node, source):
        for to_key in node["ends"]:
            tree.links.new(sock(source), sock(to_key))
        for p, kid in sorted(node["kids"].items()):
            made[0] += 1
            dot = tree.nodes.new("NodeReroute")
            dot.name = "Route"
            dot[reroute.ROUTE] = True
            dot.location = p
            tree.links.new(sock(source), dot.inputs[0])
            build(kid, key(dot.outputs[0]))

    ending = {to_key for to_key, _p in paths}
    for link in list(sock(out).links):
        if key(link.to_socket) in ending:
            tree.links.remove(link)
    build(top, out)
    return made[0]


def arrange(material):
    """Space out the colour chain of one character material: each member (or its frame) one block, `GAP` apart,
    tops level with the main group's top, left to right after it; a frame feeding a member below the blocks it feeds;
    what was right of the main group moved right as one piece. Returns the blocks moved, or [] when there was nothing."""
    tree = material.node_tree
    main = main_of(material) if tree is not None else None
    if main is None:
        return []
    links = chain_nodes(main)
    blocks = []
    for node in links:
        block = root(node)
        if block not in blocks:
            blocks.append(block)
    # Frames outside the chain that feed one of its members.
    feeders = []
    for node in links:
        for socket in node.inputs:
            for link in socket.links:
                block = root(link.from_node)
                if (block.type == "FRAME" and block not in blocks and block not in feeders
                        and block != root(main)):
                    feeders.append((block, root(node)))
    feeder_frames = []
    for frame, _consumer in feeders:
        if frame not in feeder_frames:
            feeder_frames.append(frame)

    main_left, main_top, main_right, _main_bottom = box(main)
    placed = set(blocks) | set(feeder_frames) | {root(main)}
    # What was right of the main group before, moved as one piece afterwards.
    rest = [n for n in tree.nodes if n.parent is None and n not in placed
            and box(n)[0] >= main_right]

    x = main_right + GAP
    for block in blocks:
        place(block, x, main_top)
        x = box(block)[2] + GAP
    end = x

    if feeder_frames:
        bottom = min(box(b)[3] for b in blocks)
        for frame in feeder_frames:
            consumers = [c for f, c in feeders if f == frame]
            left = min(box(c)[0] for c in consumers)
            place(frame, left, bottom - GAP)
            bottom_frame = box(frame)
            end = max(end, bottom_frame[2] + GAP)

    if rest:
        shift = end - min(box(n)[0] for n in rest)
        if shift > 0:
            for node in rest:
                move(node, shift, 0)
    return blocks + feeder_frames


def run(ctx):
    """Space out the colour chain of every material the run made (`arrange`). Returns {material name: block count}."""
    laid = {}
    for material in getattr(ctx, "materials", {}).values():
        if material is None:
            continue
        blocks = arrange(material)
        if blocks:
            laid[material.name] = len(blocks)
    return laid


# ---------------------------------------------------------------------------------- check

def overlaps(material):
    """For tests: pairs of top-level boxes right of the main group that overlap, and whether
    the chain's blocks run left to right in chain order."""
    main = main_of(material)
    if main is None:
        return [], True
    right = box(root(main))[2]
    tops = [n for n in material.node_tree.nodes if n.parent is None and n != root(main)
            and not reroute.is_route(n) and box(n)[0] >= right]
    found = []
    for i, a in enumerate(tops):
        for b in tops[i + 1:]:
            la, ta, ra, ba = box(a)
            lb, tb, rb, bb = box(b)
            if la < rb and lb < ra and ba < tb and bb < ta:
                found.append((a.name, b.name))
    blocks = []
    for node in chain_nodes(main):
        if root(node) not in blocks:
            blocks.append(root(node))
    lefts = [box(b)[0] for b in blocks]
    return found, lefts == sorted(lefts)


def all_overlaps(material):
    """For tests: every pair of top-level blocks that overlap (the reroutes aside)."""
    tops = [n for n in material.node_tree.nodes if n.parent is None and n.type != "REROUTE"]
    found = []
    for i, a in enumerate(tops):
        for b in tops[i + 1:]:
            la, ta, ra, ba = box(a)
            lb, tb, rb, bb = box(b)
            if la < rb and lb < ra and ba < tb and bb < ta:
                found.append((a.name, b.name))
    return found


def backward_links(material):
    """For tests: links between top-level blocks that run right to left."""
    found = []
    for link in reroute.links(material.node_tree):
        a, b = root(link.from_node), root(link.to_node)
        if a != b and box(a)[2] > box(b)[0]:
            found.append((link.from_node.name, link.to_node.name))
    return found
