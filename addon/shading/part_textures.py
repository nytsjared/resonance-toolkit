"""Textures a model part brings into materials it does not wear.

Zanni's `_Up3` is her fire-hair outfit, and with it her eye shows `Eye_D_2` instead of the
`Eye_D` her Eye JSON names. No JSON says so, so `data/part_textures.json`
writes it down: model, then the part (`_Up3` of the `.uemodel`), then import stem -> stem,
the stems without `T_<model>` and without extension, as in `data/states.json`.

A stem is matched against the file the material actually wears, whichever model's it is, and
the replacement is that model's: the skin `Md20011`'s Eye JSON names the default model's
`T_R2T1ZanniMd10011Eye_D`, so with her `_Up3` it shows `T_R2T1ZanniMd10011Eye_D_2`.

Applied to the texture plan once it is worked out, so the file is loaded and put in the node
like any other. A replacement that is not on disk warns and leaves the JSON's texture.
"""

import json
import re
from pathlib import Path

from ..importer import model_parts

TABLE = Path(__file__).resolve().parents[1] / "data" / "part_textures.json"
TABLE_FORMAT = 1
TEXTURE_PREFIX = "T_"
# The model a full texture name starts with: `R2T1ZanniMd10011` of `R2T1ZanniMd10011Eye_D_2`.
MODEL_OF_STEM = re.compile(r"^(?P<model>R2T1[A-Za-z]+Md\d+)")


def load(path=TABLE):
    """{model: {part: {stem: stem}}}; {} when the table is missing or unreadable."""
    try:
        with open(str(path), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    if data.get("format") != TABLE_FORMAT:
        return {}
    return {model: parts for model, parts in (data.get("models") or {}).items()
            if isinstance(parts, dict)}


def rules_for(ctx, table=None):
    """{model: {stem: stem}} for the parts this run imports (the model and its split parts)."""
    table = load() if table is None else table
    found = {}
    for path in [ctx.model_path] + list(getattr(ctx, "model_parts", None) or []):
        if path is None:
            continue
        model, part = model_parts.model_of(path), model_parts.part_of(path)
        swaps = table.get(model, {}).get(part)
        if swaps:
            found.setdefault(model, {}).update(swaps)
    return found


def split_texture(path):
    """(model, stem) of `T_<model><stem>`, or None for a file not named after a model."""
    if not path.stem.startswith(TEXTURE_PREFIX):
        return None
    found = MODEL_OF_STEM.match(path.stem[len(TEXTURE_PREFIX):])
    if found is None:
        return None
    return found.group("model"), path.stem[len(TEXTURE_PREFIX) + found.end():]


def replacement(path, new_stem):
    """The replacement in the same model's folder: `T_<that model><new stem>`."""
    model, _stem = split_texture(path)
    return path.with_name(TEXTURE_PREFIX + model + new_stem + path.suffix)


def swapped(path, rules):
    """(new path, model, stem, new stem) when a rule names this file, else None. The file
    may be another model's than the rule's -- the skin wears the default model's eye."""
    split = split_texture(path)
    if split is None:
        return None
    model, stem = split
    for swaps in rules.values():
        if stem in swaps:
            return replacement(path, swaps[stem]), model, stem, swaps[stem]
    return None


def apply(ctx, plan):
    """Swap the planned files the table names. Returns [(material, node, new path)]."""
    rules = rules_for(ctx)
    if not rules:
        return []
    done = []
    for name, nodes in list(plan.local.items()) + list(plan.outline.items()):
        for node, path in list(nodes.items()):
            found = swapped(path, rules)
            if found is None:
                continue
            new, _model, stem, new_stem = found
            if not new.is_file():
                ctx.report.warn("texture", "%s: the imported part asks for %s in %s, which is "
                                           "not on disk; %s stays" % (name, new.name, node,
                                                                      path.name))
                continue
            nodes[node] = new
            done.append((name, node, new))
            ctx.report.note("%s: %s shows %s instead of %s -- the imported part brings it "
                            "(data/part_textures.json)" % (name, node, new_stem, stem))
    return done
