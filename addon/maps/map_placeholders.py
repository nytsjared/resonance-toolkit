"""Where the map's effects sit: one empty per effect actor or particle component, in a hidden `Placeholders`
collection of the chunk.

Each empty has the actor's place, turn and size, and `source_asset`, the effect asset the game plays there, so the
effect placer can fill it later. The collection is off in the viewport and in renders until someone turns it on.
"""

import bpy

from . import map_space

LABEL = "Placeholders"
SOURCE = "source_asset"
ACTOR_TAG = "ww_map_actor"
SIZE = 0.5                          # metres: the empty's drawn size


def source_asset(effect):
    """The effect asset an effect actor or particle component plays: its `EffectData` path as an export package, else
    its first reference that is not engine code (a particle system); "" when neither is given."""
    data = (effect.get("properties") or {}).get("EffectData")
    path = data.get("AssetPathName") if isinstance(data, dict) else None
    if path and path != "None":
        path = path.split(".", 1)[0]
        if path.startswith("/Game/"):
            path = "Client/Content/" + path[len("/Game/"):]
        return path
    for ref in effect.get("refs") or ():
        if isinstance(ref, str) and not ref.startswith("/Script"):
            return ref
    return ""


def entries(manifest):
    """[(placeholder, the entry it points at)] for every placeholder whose entry is in the manifest."""
    listed = {}
    for key in {p.get("listed_in") for p in manifest.block("placeholders") if isinstance(p, dict)}:
        if key:
            listed[key] = {str(e.get("actor")): e for e in manifest.block(key) if isinstance(e, dict)}
    found = []
    for placeholder in manifest.block("placeholders"):
        if not isinstance(placeholder, dict):
            continue
        entry = listed.get(placeholder.get("listed_in"), {}).get(str(placeholder.get("ref")))
        if entry is not None:
            found.append((placeholder, entry))
    return found


def build(ctx):
    """The empties. Returns {kind: count made}."""
    made, missing = {}, 0
    collection = None
    for placeholder, entry in entries(ctx.manifest):
        actor = str(entry.get("actor"))
        if actor in ctx.known_ids or actor in ctx.effect_actors or not isinstance(entry.get("world"), dict):
            continue
        if collection is None:
            collection = bpy.data.collections.new("%s %s" % (ctx.place, LABEL))
            ctx.collection.children.link(collection)
            collection.hide_viewport = True
            collection.hide_render = True
        obj = bpy.data.objects.new(actor.rsplit(":", 1)[-1], None)
        obj.empty_display_type = "SPHERE"
        obj.empty_display_size = SIZE
        location, rotation, scale = map_space.transform(entry["world"])
        obj.location = location
        obj.rotation_mode = "QUATERNION"
        obj.rotation_quaternion = rotation
        obj.scale = scale
        obj[SOURCE] = source_asset(entry)
        obj[ACTOR_TAG] = actor
        obj["ww_map_layers"] = list(entry.get("data_layers") or ())
        collection.objects.link(obj)
        ctx.placed_ids.append(actor)
        kind = str(placeholder.get("kind") or "other")
        made[kind] = made.get(kind, 0) + 1
    missing = len(ctx.manifest.block("placeholders")) - len(entries(ctx.manifest))
    if made:
        ctx.report.note("%d effect place(s) are empties in the hidden %s collection, each naming its effect asset"
                        % (sum(made.values()), LABEL))
    if missing:
        ctx.report.warn("map", "%d placeholder(s) point at entries the manifest does not list" % missing)
    return made
