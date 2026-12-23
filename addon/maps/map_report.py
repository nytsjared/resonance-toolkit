"""The map import's report: a text datablock `WW_Map_Report_<place>`, written once at the end of an import."""

import bpy

from ..core import package

TEXT_PREFIX = "WW_Map_Report_"


def header_lines(ctx):
    data = ctx.manifest.data
    lines = [
        "%s -- map %s" % (package.PRODUCT, ctx.place),
        "",
        "Manifest     %s" % ctx.manifest.path,
        "Game         %s" % (data.get("game_version") or "unknown"),
        "World file   %s" % (ctx.world_blend or "not found"),
        "Export root  %s" % ctx.export_root,
    ]
    for label, value in ctx.counts.items():
        lines.append("%-12s %s" % (label, value))
    lines.append("")
    return lines


def manifest_lines(ctx):
    """The manifest's own `skipped`, `errors` and `limits`, as the exporter wrote them."""
    lines = []
    skipped = ctx.manifest.data.get("skipped")
    if isinstance(skipped, dict) and skipped:
        lines.append("[left out by the exporter]")
        for kind, info in sorted(skipped.items()):
            count = info.get("count") if isinstance(info, dict) else info
            reason = info.get("reason", "") if isinstance(info, dict) else ""
            lines.append("  %s: %s%s" % (kind, count, " (%s)" % reason if reason else ""))
        lines.append("")
    for key, title in (("errors", "exporter errors"), ("limits", "exporter limits")):
        entries = ctx.manifest.data.get(key) or []
        if entries:
            lines.append("[%s]" % title)
            lines.extend("  %s" % entry for entry in entries)
            lines.append("")
    return lines


def write(ctx):
    name = TEXT_PREFIX + ctx.place
    text = bpy.data.texts.get(name) or bpy.data.texts.new(name)
    text.clear()
    text.write("\n".join(header_lines(ctx)) + "\n" + ctx.report.as_text() + "\n" + "\n".join(manifest_lines(ctx)))
    return text
