"""The small formulas of a row's `map.derived` (`+ - * /`, `lerp(a, b, t)`, `clamp(x, low, high)` for numbers, colours
componentwise, `.x .y .z .w` for a vector's component, `<law> if <switch>` and `<law> if not <switch>`).

Names are the instance's values (scalars, switches, colours). A name may contain spaces (`Emissive Color`): the
instance's own names are found in the text first, longest first, and read as one name. A law whose names the instance
lacks, or that does not parse, gives None and leaves the input as filled: a bad law never stops an import.
"""

import ast
import re


def law(text, values):
    """The value of a law for this instance, or None."""
    expression, _sep, condition = text.partition(" if ")
    condition = condition.strip()
    wanted = not condition.startswith("not ")                  # `if not <switch>`: applies while the switch is off
    condition = condition[4:].strip() if not wanted else condition
    if condition and bool(values.switches.get(condition) or values.scalars.get(condition)) != wanted:
        return None
    lookup = {**values.scalars, **{k: float(v) for k, v in values.switches.items()}, **values.colors}
    spaced = {}
    for n, name in enumerate(sorted((k for k in lookup if not re.fullmatch(r"[A-Za-z_]\w*", k)), key=len,
                                    reverse=True)):
        token = "ww_name_%d" % n
        if name in expression:
            expression = expression.replace(name, token)
            spaced[token] = lookup[name]
    lookup = {**lookup, **spaced}

    def walk(node):
        if isinstance(node, ast.Constant):
            return float(node.value)
        if isinstance(node, ast.Name):
            return lookup[node.id]
        if isinstance(node, ast.Attribute) and node.attr in "xyzw" and len(node.attr) == 1:   # a vector's component
            return float(walk(node.value)["xyzw".index(node.attr)])
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return combine(lambda a, _b: -a, walk(node.operand), 0.0)
        if isinstance(node, ast.BinOp):
            ops = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b,
                   ast.Div: lambda a, b: a / b}
            return combine(ops[type(node.op)], walk(node.left), walk(node.right))
        if isinstance(node, ast.Call) and node.func.id == "clamp" and len(node.args) == 3:
            x, low, high = (walk(arg) for arg in node.args)
            return min(max(x, low), high)
        if isinstance(node, ast.Call) and node.func.id == "lerp" and len(node.args) == 3:
            a, b, t = (walk(arg) for arg in node.args)
            return combine(lambda x, y: x + y, a, combine(lambda x, y: x * y, combine(lambda x, y: x - y, b, a), t))
        raise ValueError(text)

    def combine(fn, a, b):
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return fn(a, b)
        count = min(len(x) for x in (a, b) if not isinstance(x, (int, float)))
        pick = lambda v, i: v if isinstance(v, (int, float)) else v[i]          # noqa: E731
        return tuple(fn(pick(a, i), pick(b, i)) for i in range(count))

    try:
        return walk(ast.parse(expression.strip(), mode="eval").body)
    except (AttributeError, IndexError, KeyError, SyntaxError, TypeError, ValueError, ZeroDivisionError):
        return None


def names(text):
    """The value names a law reads (spaces kept), without numbers, `lerp` and the condition."""
    expression, _sep, _condition = text.partition(" if ")
    found = []
    for part in re.split(r"[()*/+,\-]", expression):
        part = re.sub(r"\.[xyzw]$", "", part.strip())
        if part and part != "lerp" and not re.fullmatch(r"[\d.]+", part):
            found.append(part)
    return found
