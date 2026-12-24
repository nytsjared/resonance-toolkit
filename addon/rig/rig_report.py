"""The rig report's summary block.

The stages already say a great deal as they run, and those notes stay. The summary is
different: a **block at the top that answers seven questions directly**, so the user does
not have to reconstruct an answer by reading forty notes in order.

⚠ **Read off the rig as it is now, not out of the accumulated notes.** A note records
what a stage believed at the time; this block records what is actually there when the
report is written, so a later step that changed something cannot leave the summary
saying otherwise. It is also why it works when only some stages have run -- every line
degrades to "no rig generated yet" on its own.

The seven, in order, after a body type line:

    1. the game bones the binding table matched to a rig bone and those it did not, then
       how every game bone is driven: by a control, a constraint, or parenting only
    2. the binding layer's rest-match check, listing any bone off by more than its
       tolerance (`rig_bind.REST_TOLERANCE`, `rig_bind.ANGLE_TOLERANCE`)
    3. the twist constants used for the body type, flagged when provisional
    4. chains found, by prefix and count, and which were rigged
    5. `Bone_Other*` bones found, since the user has to triage them by hand
    6. any skeleton feature detected as absent
    7. Rigify's own generation errors, verbatim

⚠ **Seven is the checklist, and a test walks it.** Each line carries its number so a
missing one is visible rather than merely absent. The corrective and mode lines follow,
unnumbered.
"""

from . import chain_rig, corrective, metarig, modes, rig_bind, skeleton, twist

WIDTH = 13
UNKNOWN = "--"


def row(label, text):
    return "%-*s %s" % (WIDTH, label, text)


def counted(grouped, order=None):
    """`Hair 48, Skirt 38, ...` from the skeleton's classification."""
    names = order or sorted(grouped)
    return ", ".join("%s %d" % (name, len(grouped[name]))
                     for name in names if grouped.get(name))


def match_lines(armature, rig, features, grouped):
    """The binding table's matches and misses, then how every game bone is driven --
    always, even when nothing is missing.

    ⚠ Three groups, not two. Splitting the skeleton into "follows a control" and
    "follows nothing" would put every twist bone in the second -- the twist and
    corrective bones are driven by constraint rather than by a control, and a report
    that calls them undriven is telling the user something false.
    """
    if rig is None:
        return [row("1 Bound", "no rig generated yet")]

    mapped, missing = rig_bind.pairs(armature, rig, features)
    lines = [row("1 Bound", "%d of %d bone(s) in the binding table%s"
                 % (len(mapped), len(mapped) + len(missing),
                    "" if not missing else "; %d unmatched: %s"
                    % (len(missing), ", ".join(missing[:4]))))]

    controlled = {game for game, _t in mapped}
    controlled |= {game for game, _t in rig_bind.chain_pairs(armature, rig)}
    constrained = {b.name for b in armature.pose.bones
                   if b.name not in controlled
                   and any(c.name in (twist.CONSTRAINT_NAME, corrective.CONSTRAINT_NAME)
                           for c in b.constraints)}
    inherited = [b.name for b in armature.data.bones
                 if b.name not in controlled and b.name not in constrained]

    lines.append(row("", "%d follow a control, %d a twist or corrective constraint, %d only the game "
                         "skeleton's own parenting"
                     % (len(controlled), len(constrained), len(inherited))))
    if inherited:
        lines.append(row("", "inherited only: %s%s"
                         % (", ".join(sorted(inherited)[:6]),
                            " ..." if len(inherited) > 6 else "")))
    return lines


def rest_line(armature, rig, features):
    """The rest-match check -- and it says so when it is clean, so silence is never the answer."""
    if rig is None:
        return row("2 Rest check", "no rig generated yet")
    if not rig_bind.at_rest(rig):
        return row("2 Rest check", "skipped -- the rig is not in its rest pose")

    mapped, _missing = rig_bind.pairs(armature, rig, features)
    checked = mapped + rig_bind.chain_pairs(armature, rig)
    off = rig_bind.rest_mismatch(armature, rig, checked)
    if not off:
        return row("2 Rest check", "clean -- all %d within %g m and %g deg"
                   % (len(checked), rig_bind.REST_TOLERANCE, rig_bind.ANGLE_TOLERANCE))
    worst = sorted(off.items(), key=lambda kv: -kv[1][1])
    return row("2 Rest check", "%d off: %s"
               % (len(off), ", ".join("%s %.2f deg %.5f m" % (n, a, l)
                                      for n, (l, a) in worst[:4])))


def twist_line(armature, body_type):
    """The twist constants actually used, not just the count."""
    done = [b.name for b in armature.pose.bones
            if any(c.name == twist.CONSTRAINT_NAME for c in b.constraints)]
    if not done:
        return [row("3 Twist", "no twist bones constrained")]

    thigh = twist.THIGH_K_BY_BODY.get(body_type, twist.THIGH_K)
    lines = [row("3 Twist", "%d bone(s); upper arm k=%s, thigh k=%.2f, calf %.2f"
                 % (len(done),
                    twist.UPPER_ARM_K.get(body_type, twist.UPPER_ARM_DEFAULT),
                    thigh, twist.CALF_INFLUENCE))]
    if body_type in twist.CALF_PROVISIONAL:
        lines.append(row("", "⚠ the calf ratio is provisional on %s -- no sampled "
                             "animation moved the ankle far enough to fit it" % body_type))
    if body_type not in twist.UPPER_ARM_K and not skeleton.is_rig_kind(armature):
        lines.append(row("", "⚠ no upper-arm constant for %s; the default was used"
                         % body_type))
    return lines


def chain_lines(armature, rig, grouped):
    """The chains found, and those rigged."""
    lines = [row("4 Chains", counted(grouped, metarig.CHAIN_COLLECTIONS)
                 or "none found")]
    if rig is None:
        lines.append(row("", "no rig generated yet, so none is rigged"))
        return lines

    rigged = chain_rig.existing_chains(rig)
    if not rigged:
        lines.append(row("", "none rigged with Rig Selected Chain"))
    else:
        lines.append(row("", "%d rigged with Rig Selected Chain: %s"
                         % (len(rigged),
                            ", ".join("%s -> %s" % (root, handle)
                                      for root, handle in sorted(rigged.items())[:4]))))
    return lines


def other_line(grouped):
    """The bones the user has to triage by hand."""
    found = sorted(grouped.get(skeleton.OTHER, ()))
    if not found:
        return row("5 Bone_Other", "none")
    return row("5 Bone_Other", "%d to triage by hand: %s"
               % (len(found), ", ".join(found[:6])))


def feature_line(features):
    """The skeleton's feature detections, absences included."""
    return row("6 Features", features.summary())


def rigify_line(report):
    """Rigify's own errors, verbatim. `rig_generate` records them as warnings."""
    found = [m for m in report.by_category().get("rig", ())
             if m.startswith("Rigify ")]
    if not found:
        return row("7 Rigify", "generated without errors")
    return row("7 Rigify", found[0] if len(found) == 1
               else "%d errors; first: %s" % (len(found), found[0]))


def constraint_line(armature):
    """How many of the addon's constraints on the armature are live, and the chain bind: not one of the seven,
    but the first thing to check when a pose looks wrong."""
    live = len([c for _b, c in modes.constraints(armature) if not c.mute])
    chains = ("chain bind live" if modes.chain_bind_live(armature)
              else "chain bind released for physics")
    return row("Constraints", "%d of %d live, %s" % (live, len(modes.constraints(armature)), chains))


def corrective_line(armature, grouped):
    """Correctives: driven and collected are different numbers, and both are worth saying."""
    driven = [b.name for b in armature.pose.bones
              if any(c.name == corrective.CONSTRAINT_NAME for c in b.constraints)]
    found = grouped.get(skeleton.CORRECTIVE, ())
    return row("Correctives", "%d of %d driven; the crease bones stay hand tweaks"
               % (len(driven), len(found)))


def lines(report, armature, rig=None):
    """The whole summary block."""
    if armature is None:
        return [row("Armature", "none found")]

    features = skeleton.detect(armature)
    grouped = skeleton.classify_all(armature)
    body_type = skeleton.body_type(armature) or UNKNOWN

    out = [row("Body type", body_type)]
    out += match_lines(armature, rig, features, grouped)
    out.append(rest_line(armature, rig, features))
    out += twist_line(armature, body_type)
    out += chain_lines(armature, rig, grouped)
    out.append(other_line(grouped))
    out.append(feature_line(features))
    out.append(rigify_line(report))
    out.append(corrective_line(armature, grouped))
    out.append(constraint_line(armature))
    return out
