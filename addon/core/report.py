"""Warning collection, shared by every stage.

Only `write_datablock` touches Blender data: the last stage calls it to write the report
into a text datablock. A stage records a problem and carries on -- only the pre-checks abort.
"""

# The report's categories. `setup` holds pipeline-level problems that belong to no stage
# (an export root that could not be detected, for one).
CATEGORIES = (
    "json",      # main or _HET JSON missing or unreadable
    "texture",   # texture file not found, or a node left on its template placeholder
    "common",    # common-texture conflict
    "value",     # group input with no value in the JSON
    "material",  # material name matched no template rule
    "modifier",  # GN_Outlines slot overflow, missing Bip001Head
    "effect",    # a compendium effect that could not be built or filled
    "fur",       # NG_FurAlpha and GN_FurFins
    "glass",     # the lens and the refraction
    "heart",     # the compendium's WW - Heart material
    "blackhole", # Daniya's star material and her black hole's portal meshes
    "rig",       # skeleton, metarig and binding problems
    "setup",     # scene, import and path problems
    "map",       # map manifests: placements, meshes and lights left out or changed
)


# Shown at the end of a report that names a texture file nothing could find. A JSON asking
# for a file that is not on disk almost always means the export is incomplete.
EXPORT_HINT = (
    "Some textures the JSONs name are not on disk. Check the export covers everything: "
    "the whole Character/Role folder, since characters borrow each other's textures, plus "
    "Export Textures and Export Properties (.json) on this character's Model folder.")


TEXT_NAME = "WW_Setup_Report"
WARNINGS = "ww_warnings"                    # on the report text: the warning count
BY_CATEGORY = "ww_warnings_by_category"     # and per category


def header_lines(ctx):
    """What the run was, above the warnings."""
    from . import package
    lines = [
        "%s -- %s" % (package.PRODUCT, ctx.character or "unknown character"),
        "",
        "Model        %s" % ctx.model_path,
    ]
    for part in getattr(ctx, "import_parts", None) or []:
        lines.append("Part         %s (%s)" % (part.path, part.join))
    lines += [
        "Shader       %s" % ctx.shader_blend,
        "Export root  %s" % (ctx.export_root or "not detected"),
        "Shading      %s" % (ctx.generations or "not decided"),
    ]
    from ..importer import mesh_split
    parts = mesh_split.objects(ctx)
    if parts:
        lines.append("Objects      %s" % ", ".join(o.name for o in parts))
    if ctx.armature is not None:
        lines.append("Armature     %s" % ctx.armature.name)
    if ctx.bangs is not None:
        lines.append("Bangs        %s" % ctx.bangs.name)
    lines.append("Counts       %d material(s), %d outline copies, %d image(s)"
                 % (len(ctx.materials), len(ctx.outlines), len(ctx.images)))
    lines.append("")
    return lines


def text_name(character):
    """One report per character: `WW_Setup_Report_<Char>`."""
    return "%s_%s" % (TEXT_NAME, character) if character else TEXT_NAME


def write_datablock(ctx, name=None):
    """The whole report as a text datablock, replacing any earlier one of this
    character's."""
    import bpy
    name = name or text_name(ctx.character)
    text = bpy.data.texts.get(name)
    if text is None:
        text = bpy.data.texts.new(name)
    text.clear()
    text.write("\n".join(header_lines(ctx)) + ctx.report.as_text())
    # A text datablock has no user, so a later purge would take the report with it.
    text.use_fake_user = True
    # What the panel shows without reading the text: the warning count, per category.
    text[WARNINGS] = len(ctx.report)
    text[BY_CATEGORY] = {c: len(m) for c, m in ctx.report.by_category().items()}
    return text


def counts(text):
    """(warnings, {category: count}) a report text was written with, or None for one written before counts were kept
    or by hand."""
    if text is None or WARNINGS not in text:
        return None
    return int(text[WARNINGS]), {k: int(v) for k, v in (text.get(BY_CATEGORY) or {}).items()}


def summary_line(text, limit=2):
    """`12 warnings: texture 7, value 5` (the two largest categories) for the panel, short enough for the sidebar's
    default width, or None."""
    found = counts(text)
    if found is None:
        return None
    total, by_category = found
    if not total:
        return "No setup warnings"
    top = sorted(by_category.items(), key=lambda item: -item[1])
    return "%d warning%s: %s" % (total, "" if total == 1 else "s", ", ".join("%s %d" % item for item in top[:limit]))


def short_line(text):
    """(line, icon) for the panel's one status line under Run Setup: `32 warnings` or `No warnings`; `Setup report`
    for a report written before counts were kept. The categories are `summary_line`'s, in the button's tooltip."""
    found = counts(text)
    if found is None:
        return "Setup report", "TEXT"
    total = found[0]
    if not total:
        return "No warnings", "CHECKMARK"
    return "%d warning%s" % (total, "" if total == 1 else "s"), "ERROR"


def _wrap(text, width=86):
    """Break a long line for the text datablock, which does not wrap on its own."""
    lines, current = [], ""
    for word in text.split():
        if current and len(current) + 1 + len(word) > width:
            lines.append(current)
            current = word
        else:
            current = current + " " + word if current else word
    if current:
        lines.append(current)
    return lines


class Report:
    """Warnings and notes from one run."""

    def __init__(self):
        self.warnings = []      # (category, message)
        self.notes = []         # message
        self.missing_files = []  # (file stem, where it was wanted)

    def warn(self, category, message):
        if category not in CATEGORIES:
            raise ValueError("unknown report category: %r" % (category,))
        self.warnings.append((category, str(message)))

    def note(self, message):
        self.notes.append(str(message))

    def missing_file(self, stem, where):
        """A texture a JSON names that is not on disk. Also warn -- this only adds the hint."""
        entry = (str(stem), str(where))
        if entry not in self.missing_files:
            self.missing_files.append(entry)

    def __len__(self):
        return len(self.warnings)

    def __bool__(self):
        # Without this, __len__ makes an empty report falsy, and every `if report:` guard
        # in a stage silently drops its first warning.
        return True

    def by_category(self):
        """{category: [message, ...]} in CATEGORIES order, skipping the empty ones."""
        grouped = {}
        for category, message in self.warnings:
            grouped.setdefault(category, []).append(message)
        return {c: grouped[c] for c in CATEGORIES if c in grouped}

    def summary(self):
        if not self.warnings:
            return "Finished with no warnings"
        return "Finished with %d warning%s" % (
            len(self.warnings), "" if len(self.warnings) == 1 else "s")

    def as_text(self):
        lines = [self.summary(), ""]
        for category, messages in self.by_category().items():
            lines.append("[%s]" % category)
            lines.extend("  " + m for m in messages)
            lines.append("")
        if self.notes:
            lines.append("[notes]")
            lines.extend("  " + n for n in self.notes)
            lines.append("")
        if self.missing_files:
            lines.append("[check the export]")
            lines.extend("  " + line for line in _wrap(EXPORT_HINT))
            lines.append("  Not found: %s"
                         % ", ".join(sorted({stem for stem, _ in self.missing_files})))
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    def print(self, prefix="Resonance Toolkit: "):
        for line in self.as_text().splitlines():
            print(prefix + line if line else prefix.rstrip())
