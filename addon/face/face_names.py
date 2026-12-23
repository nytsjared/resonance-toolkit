"""What a slider's label says.

The shape-key names are the game's, and a panel of them as floating text is unreadable.
So a labelled control shows a short human label instead, and the bone keeps the exact key
name, which is what the N-panel and the outliner show.

Some of these are a reading of the game's name, not a measurement. `Ennui`,
`Blephar`, `Insipid`, `Nutcracker` and `Trapezoid` are translations of the original and
their label here is a guess at what the shape does. They are all in this one table so
they are cheap to correct; nothing else in the addon reads a display name.

Not the `S_` slots. Naming those per character is out of scope, so they keep their slot
number, which is all anyone can honestly say about them.
"""

LABELS = {
    # --- brows
    "B_Anger": "Anger",
    "B_Happy": "Happy",
    "B_Cheerful": "Cheerful",
    "B_Sad": "Sad",
    "B_Flat": "Flat",
    "B_Puzzled": "Puzzled",
    "B_Up_Add": "Up / Down",
    "B_Inside_Add": "Inside",
    # One two-sided control, + raising the character's left brow.
    "B_AH": "Tilt L / R",
    "B_AH_R": "Tilt L / R",

    # --- eyes
    "E_Close": "Blink",
    "E_Anger": "Anger",
    "E_Sad": "Sad",
    "E_Stare": "Stare",
    "E_Blephar": "Lid",
    "E_Smile": "Smile",
    "E_Squint": "Squint",
    "E_Focus": "Focus",
    "E_Insipid": "Dull",

    # --- pupils
    "Pupil": "Look",
    "Pupil_Both": "Look (both)",
    "Pupil_Scale": "Size",

    # --- mouth
    "M_Smile": "Smile",
    "M_Ennui": "Bored",
    "M_Squint": "Squint",
    "M_Scared_Up": "Scared up",
    "M_Scared_Down": "Scared down",
    "M_meow": "Meow",
    "M_OpenSmall": "Open small",
    "M_Laugh": "Laugh",
    "M_Scared": "Scared",
    "M_ScaredTooth": "Scared teeth",
    "M_Anger": "Anger",
    "M_Puff": "Puff",
    "M_Trapezoid": "Trapezoid",
    "M_O": "O shape",
    "M_A": "A shape",
    "M_Nutcracker": "Nutcracker",
    "M_Close": "Close",
    "M_pout_Up": "Pout upper",
    "M_pout_Down": "Pout lower",

    # --- vowels. These are the game's own and already short.
    "Aa": "Aa", "A": "A", "E": "E", "I": "I", "O": "O", "U": "U",
    "UTooth": "U teeth",

    # --- mouth position
    "P_M_LMove_Add": "Move",
    "P_M_jawLeft": "Jaw L / R",
    "P_Nose_Up": "Nose up / dn",
    "P_M_L_Add": "Corner L",
    "P_M_R_Add": "Corner R",
    "P_M_ZL_Add": "Depth L",
    "P_M_ZR_Add": "Depth R",
    "P_M_Stretch": "Stretch",
    "P_M_Forward": "Forward",
    "P_M_MidPoint_Up": "Mid upper",
    "P_M_MidPoint_Down": "Mid lower",
    "P_M_MidPoint_Add": "Mid",
    "P_M_UpDownView_Add": "Up / dn view",
    "P_M_Scale_Add": "Scale",

    # --- contour
    "C_ZL_Face": "Depth L",
    "C_ZR_Face": "Depth R",
    "C_Up_Face": "Up",
    "C_Down_Face": "Down",
    "C_M_Distant": "Distant",
}

def label_for(base):
    """The short label for a control's base name, falling back to the name itself.

    The fallback is deliberate: an `S_` slot or a key from a future generation has no
    honest short name, and showing the raw one is better than inventing one.
    """
    return LABELS.get(base, base)
