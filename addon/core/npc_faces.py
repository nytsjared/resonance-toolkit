"""An NPC look's face: the `_Seq` model when the export holds it, else the one the look names.

The game's look lists name the flat face (`FemaleM_Face13`), which carries a low-resolution face drawn with a
FaceAniMap; the `_Seq` model beside it (`FemaleM_Face13_Seq`) is the full face. A look takes the `_Seq` face when the
export has it (its `.uemodel` and its JSON), and each material the look names for the face moves to its `_Seq` twin
(`MI_FemaleM_Face22_02` -> `MI_FemaleM_Face22_02_Seq`); a material without one is left to the face's own.
"""

from pathlib import Path

SEQ = "_Seq"


def seq_face(export_root, package):
    """The `_Seq` face's package for a look's face package, or None when the export does not hold it."""
    if not package or export_root is None or package.endswith(SEQ):
        return None
    candidate = package + SEQ
    root = Path(export_root)
    if (root / (candidate + ".uemodel")).is_file() and (root / (candidate + ".json")).is_file():
        return candidate
    return None


def seq_material(export_root, package):
    """The `_Seq` twin of a face material's package, or None when the export has no JSON for it."""
    if not package or export_root is None:
        return None
    if package.endswith(SEQ):
        return package
    candidate = package + SEQ
    return candidate if (Path(export_root) / (candidate + ".json")).is_file() else None
