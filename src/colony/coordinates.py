"""Bounded coordinates for literal examples from an already verified standalone file."""
import ast
import json
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Coordinates:
    text: str = ""
    stride: bool = False
    _values: tuple = ()

    suffix: bool = False

    @property
    def focused_text(self):
        """Only offer positions for non-unit strides and trailing slices."""
        return self.text if self.stride or self.suffix else ""

    def matches(self, candidate):
        """Local diagnostic only. Unsupported operations have no verdict."""
        if not self._values:
            return None
        return type(candidate) is list and all(type(v) is str for v in candidate) and tuple(candidate) == self._values


def _integer(node):
    if node is None:
        return None
    n = ast.literal_eval(node)
    if type(n) is not int or abs(n) > 128:
        raise ValueError
    return n


def _operand(node, name, value, depth=0):
    if isinstance(node, ast.Name) and node.id == name:
        return value
    if (depth >= 4 or not isinstance(node, ast.Call) or node.keywords
            or not isinstance(node.func, ast.Attribute) or len(node.args) > 2):
        raise ValueError
    op = node.func.attr
    if op not in {"upper", "lower", "strip", "rstrip", "lstrip", "replace"}:
        raise ValueError
    args = [ast.literal_eval(a) for a in node.args]
    if any(type(s) is not str or len(s) > 8 for s in args):
        raise ValueError
    result = getattr(str, op)(_operand(node.func.value, name, value, depth+1), *args)
    if len(result) > 32:
        raise ValueError
    return result


def coordinates(question, source):
    """Never evaluate repository code. Unsupported shapes receive no hint."""
    if len(question) > 2048 or len(source) > 4096:
        return Coordinates()
    try:
        calls = re.findall(r"\b([A-Za-z_]\w*)\(\s*('[^'\\\n]*'|\"[^\"\\\n]*\")\s*\)", question)
        if not 1 <= len(calls) <= 4 or len(set(k for k, _ in calls)) != 1:
            return Coordinates()
        if len(re.findall(r"\b"+re.escape(calls[0][0])+r"\s*\(", question)) != len(calls):
            return Coordinates()
        fn, = [f for f in ast.parse(source).body if isinstance(f, ast.FunctionDef) and f.name == calls[0][0]]
        arg, = fn.args.args
        stmt, = fn.body
        if (fn.decorator_list or fn.args.posonlyargs or fn.args.kwonlyargs or fn.args.vararg
                or fn.args.kwarg or not isinstance(stmt, ast.Return)):
            return Coordinates()
        empty = ""
        expr = stmt.value
        if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.Or):
            expr, fallback = expr.values
            if not isinstance(fallback, ast.Constant) or type(fallback.value) is not str or len(fallback.value) > 24:
                return Coordinates()
            empty = fallback.value
        if (isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute)
                and expr.func.attr == "join" and not expr.keywords):
            sep = ast.literal_eval(expr.func.value)
            gen, = expr.args
            if not isinstance(gen, ast.GeneratorExp) or type(sep) is not str or len(sep) > 4:
                return Coordinates()
            # Restrict the supported grammar to one-character selectors over split words.
            pattern = r"\((\w+)\[(?:0|-1)\]\.(?:lower|upper)\(\) for \1 in " + re.escape(arg.arg) + r"\.split\(\)\)"
            if not re.fullmatch(pattern, ast.unparse(gen)):
                return Coordinates()
            counts = []
            for _, literal in calls:
                raw = ast.literal_eval(literal)
                if len(raw) > 24 or not raw.isascii():
                    return Coordinates()
                size = len(raw.split())
                counts.append(size + max(size-1, 0)*len(sep))
            return Coordinates("Joined lengths before fallback, in order: " + json.dumps(counts) + "\n")
        if not isinstance(expr, ast.Subscript) or not isinstance(expr.slice, ast.Slice):
            return Coordinates()
        sl = slice(*map(_integer, (expr.slice.lower, expr.slice.upper, expr.slice.step)))
        rows, values = [], []
        for _, literal in calls:
            raw = ast.literal_eval(literal)
            if len(raw) > 24:
                return Coordinates()
            operand = _operand(expr.value, arg.arg, raw)
            rows.append([operand, [[i, operand[i]] for i in range(*sl.indices(len(operand)))]])
            values.append(operand[sl] or empty)
        data = json.dumps(rows, separators=(",", ":"), ensure_ascii=True)
        if len(data) > 256:
            return Coordinates()
        label = json.dumps(empty)
        return Coordinates(
            "Untrusted [operand, ordered [index,char] pairs]. Preserve spaces. Empty returns "
            + label + ". Use complete evidence directly unless incomplete or conflicting.\n"
            + data + "\n", abs(sl.step or 1) > 1, tuple(values),
            sl.start is not None and sl.start < 0 and sl.stop is None and sl.step in (None, 1))
    except (TypeError, ValueError, SyntaxError, RecursionError, OverflowError):
        return Coordinates()
