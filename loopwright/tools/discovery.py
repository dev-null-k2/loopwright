"""TWO WAYS TO SPEND FEWER TOKENS ON TOOLS: load them when needed, and call them from code.

1. DEFERRED LOADING (Options.tool_search). Every tool's schema is part of the
   prompt, and the prompt is paid for again on every round of the loop. With
   two dozen tools that is thousands of tokens a call, most of them for tools
   this request will never use. With deferred loading only a handful of tools
   are sent in full; the rest appear as one line of names, and the model loads
   the ones it needs with `search_tools`. Their schemas join the prompt from
   the next call on. Anthropic measured an 85% cut in tool tokens this way,
   and better tool choice with large toolsets (anthropic.com/engineering/advanced-tool-use).

2. CODE MODE (Options.code_mode). In the normal loop, every tool result goes
   back into the context, and the model is called again to decide the next
   step, even when the steps were obvious from the start: compute this, then
   save it. With `run_tool_script` the model writes the steps once, as a short
   script that calls tools as functions; the harness runs it and only what the
   script prints comes back. Intermediate results never enter the context,
   and one model call does the work of several.

The script is NOT Python run by Python. It is parsed with `ast` and walked by
the small interpreter below, which allows a fixed subset (assignments, if,
for over a list or range, arithmetic, comparisons, f-strings, list and dict
literals, indexing, a few builtins and string/list/dict methods) and nothing
else: no imports, no attributes beyond that list, no dunder names, no while
loops, bounded steps. Every tool the script calls goes through the same tool
gate as a direct call, so the schema check, the budget, approvals and the
taint lock all still apply, one call at a time.
"""

from __future__ import annotations

import ast
import json
import re
from typing import Any

from loopwright.tools.registry import Tool, ToolContext, ToolError

ALWAYS = ("search_tools", "run_tool_script", "search_knowledge", "remember", "recall", "open_memory")   # sent in full every call
MAX_STEPS = 5000
MAX_CALLS = 20
MAX_TEXT = 20_000
BUILTINS = {"len": len, "str": str, "int": int, "float": float, "round": round, "sum": sum, "min": min, "max": max,
            "sorted": sorted, "abs": abs, "list": list, "dict": dict, "bool": bool, "range": None, "print": None,
            "enumerate": lambda items: list(enumerate(items))}
METHODS = {"get", "keys", "values", "items", "append", "extend", "join", "lower", "upper", "strip", "split", "replace",
           "startswith", "endswith", "count", "index", "title"}      # not str.format: "{0.__class__}" reads attributes
BINARY = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b, ast.Div: lambda a, b: a / b,
          ast.FloorDiv: lambda a, b: a // b, ast.Mod: lambda a, b: a % b, ast.Pow: lambda a, b: a ** b if abs(b) <= 64 else _limit("exponent")}
COMPARE = {ast.Eq: lambda a, b: a == b, ast.NotEq: lambda a, b: a != b, ast.Lt: lambda a, b: a < b, ast.LtE: lambda a, b: a <= b,
           ast.Gt: lambda a, b: a > b, ast.GtE: lambda a, b: a >= b, ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b}


def _limit(what: str) -> Any:
    raise ToolError(f"the script went over a limit: {what}")


# ------------------------------------------------------------------ search_tools

def search_tools(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    if ctx.catalog is None or ctx.load_tools is None:
        raise ToolError("deferred tool loading is not on for this turn")
    query = str(args.get("query", "")).lower()
    words = set(re.findall(r"[a-z0-9]+", query))
    scored = []
    for name, description in ctx.catalog():
        text = f"{name.replace('_', ' ')} {description}".lower()
        score = (5 if name.lower() == query.strip() else 0) + sum(1 for w in words if w in text) \
            + sum(2 for w in words if w in name.lower())
        if score:
            scored.append((score, name, description))
    found = [(n, d) for _, n, d in sorted(scored, key=lambda x: (-x[0], x[1]))[:int(args.get("limit") or 3)]]
    ctx.load_tools([n for n, _ in found])
    return {"query": str(args.get("query", "")), "loaded": [{"name": n, "description": d} for n, d in found],
            "note": "these tools can be called from now on" if found else "no tool matched; try other words"}


def search_tools_tool() -> Tool:
    return Tool("search_tools", "Find and load tools that are not in your toolset yet. The names of every tool you can load "
                "are listed under 'Tools on request'. Describe what you need (or give a tool's name); the best matches "
                "are loaded and can be called from your next step.",
                {"type": "object", "properties": {"query": {"type": "string", "description": "what the tool should do, or its name"},
                                                  "limit": {"type": "integer", "description": "how many to load, default 3"}},
                 "required": ["query"], "additionalProperties": False}, search_tools)


# ------------------------------------------------------------------ run_tool_script: the interpreter

class _Script:
    def __init__(self, ctx: ToolContext, code: str):
        self.ctx, self.code = ctx, code
        self.vars: dict[str, Any] = {}
        self.printed: list[str] = []
        self.steps = self.calls = 0
        self.called: list[str] = []

    def tick(self) -> None:
        self.steps += 1
        if self.steps > MAX_STEPS:
            _limit(f"more than {MAX_STEPS} steps")

    def run(self) -> None:
        try:
            tree = ast.parse(self.code, mode="exec")
        except SyntaxError as exc:
            raise ToolError(f"the script does not parse: line {exc.lineno}: {exc.msg}") from exc
        for node in tree.body:
            self.statement(node)

    def statement(self, node: ast.stmt) -> None:
        self.tick()
        if isinstance(node, ast.Expr):
            self.value(node.value)
        elif isinstance(node, ast.Assign):
            result = self.value(node.value)
            for target in node.targets:
                self.assign(target, result)
        elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name) and type(node.op) in BINARY:
            self.vars[self.name(node.target.id)] = BINARY[type(node.op)](self.value(node.target), self.value(node.value))
        elif isinstance(node, ast.If):
            for child in node.body if self.value(node.test) else node.orelse:
                self.statement(child)
        elif isinstance(node, ast.For) and not node.orelse:
            items = self.value(node.iter)
            if not isinstance(items, (list, tuple, dict, str)) or len(items) > 1000:
                _limit("a for loop runs over a list, a range or a dict of at most 1,000 items")
            for item in items:
                self.assign(node.target, item)
                for child in node.body:
                    self.statement(child)
        elif isinstance(node, ast.Pass):
            pass
        else:
            raise ToolError(f"not allowed in a tool script: {type(node).__name__} (line {node.lineno})")

    def assign(self, target: ast.expr, value: Any) -> None:
        if isinstance(target, ast.Name):
            self.vars[self.name(target.id)] = value
        elif isinstance(target, ast.Tuple) and isinstance(value, (list, tuple)) and len(value) == len(target.elts):
            for t, v in zip(target.elts, value, strict=True):
                self.assign(t, v)
        elif isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name):
            container = self.value(target.value)
            if not isinstance(container, (list, dict)):
                raise ToolError("only lists and dicts can be assigned into")
            container[self.value(target.slice)] = value
        else:
            raise ToolError("assign to a name, a pair of names, or an item of a list or dict")

    @staticmethod
    def name(name: str) -> str:
        if name.startswith("_"):
            raise ToolError(f"names may not start with an underscore: {name}")
        return name

    def value(self, node: ast.expr) -> Any:
        self.tick()
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            if node.id in self.vars:
                return self.vars[node.id]
            if node.id in ("True", "False", "None"):
                return {"True": True, "False": False, "None": None}[node.id]
            raise ToolError(f"unknown name: {node.id}")
        if isinstance(node, ast.JoinedStr):            # an f-string: its values, formatted with the mini-language only
            parts = []
            for v in node.values:
                if isinstance(v, ast.FormattedValue):
                    val = self.value(v.value)
                    val = repr(val) if v.conversion == ord("r") else val
                    parts.append(format(val, self.value(v.format_spec)) if v.format_spec else str(val))
                else:
                    parts.append(str(v.value))
            return "".join(parts)[:MAX_TEXT]
        if isinstance(node, ast.List):
            return [self.value(e) for e in node.elts]
        if isinstance(node, ast.Tuple):
            return tuple(self.value(e) for e in node.elts)
        if isinstance(node, ast.Dict):
            return {self.value(k): self.value(v) for k, v in zip(node.keys, node.values, strict=True) if k is not None}
        if isinstance(node, ast.BinOp) and type(node.op) in BINARY:
            left, right = self.value(node.left), self.value(node.right)
            if isinstance(node.op, ast.Mult) and any(isinstance(a, (str, list)) and isinstance(b, int) and len(a) * b > MAX_TEXT
                                                     for a, b in ((left, right), (right, left))):
                _limit(f"a value longer than {MAX_TEXT:,}")          # checked before it is built, not after
            out = BINARY[type(node.op)](left, right)
            if isinstance(out, (str, list)) and len(out) > MAX_TEXT:
                _limit(f"a value longer than {MAX_TEXT:,}")
            return out
        if isinstance(node, ast.UnaryOp):
            operand = self.value(node.operand)
            if isinstance(node.op, ast.Not):
                return not operand
            if isinstance(node.op, ast.USub):
                return -operand
            return operand
        if isinstance(node, ast.BoolOp):
            values = [self.value(v) for v in node.values]
            return all(values) if isinstance(node.op, ast.And) else next((v for v in values if v), values[-1])
        if isinstance(node, ast.Compare):
            left = self.value(node.left)
            for op, right in zip(node.ops, node.comparators, strict=True):
                if type(op) not in COMPARE:
                    raise ToolError(f"comparison not allowed: {type(op).__name__}")
                value = self.value(right)
                if not COMPARE[type(op)](left, value):
                    return False
                left = value
            return True
        if isinstance(node, ast.IfExp):
            return self.value(node.body) if self.value(node.test) else self.value(node.orelse)
        if isinstance(node, ast.Subscript):
            container = self.value(node.value)
            if isinstance(node.slice, ast.Slice):
                s = node.slice
                return container[self.value(s.lower) if s.lower else None:self.value(s.upper) if s.upper else None]
            try:
                return container[self.value(node.slice)]
            except (KeyError, IndexError, TypeError) as exc:
                raise ToolError(f"no such item: {exc}") from exc
        if isinstance(node, ast.Call):
            return self.call(node)
        raise ToolError(f"not allowed in a tool script: {type(node).__name__}")

    def call(self, node: ast.Call) -> Any:
        if node.args and any(isinstance(a, ast.Starred) for a in node.args) or any(k.arg is None for k in node.keywords):
            raise ToolError("no * or ** in calls")
        if isinstance(node.func, ast.Attribute):          # a method: only on plain values, and only from a short list
            target, method = self.value(node.func.value), node.func.attr
            if method not in METHODS or not isinstance(target, (str, list, dict)):
                raise ToolError(f"method not allowed: .{method}()")
            out = getattr(target, method)(*[self.value(a) for a in node.args], **{k.arg: self.value(k.value) for k in node.keywords})
            return list(out) if method in ("keys", "values", "items") else out
        if not isinstance(node.func, ast.Name):
            raise ToolError("call a tool or a builtin by its name")
        name = node.func.id
        args = [self.value(a) for a in node.args]
        kwargs = {k.arg: self.value(k.value) for k in node.keywords}
        if name == "print":
            line = " ".join(str(a) for a in args)
            self.printed.append(line[:2000])
            if sum(len(p) for p in self.printed) > MAX_TEXT:
                _limit(f"more than {MAX_TEXT:,} characters printed")
            return None
        if name == "range":
            if any(not isinstance(a, int) for a in args) or len(range(*args)) > 1000:
                _limit("range() of at most 1,000 integers")
            return list(range(*args))
        if name in BUILTINS:
            return BUILTINS[name](*args, **kwargs)
        if name in ("run_tool_script", "search_tools"):
            raise ToolError(f"{name} cannot be called from inside a script")
        if args:
            raise ToolError(f"call tools with named arguments: {name}(argument=value)")
        self.calls += 1
        if self.calls > MAX_CALLS:
            _limit(f"more than {MAX_CALLS} tool calls")
        self.called.append(name)
        outcome = self.ctx.call_tool(name, kwargs)          # through the tool gate, exactly like a direct call
        text = outcome.content
        body = re.search(r"<untrusted_content[^>]*>\n?(.*?)\n?</untrusted_content>", text, re.S)
        try:
            data = json.loads(body.group(1) if body else text)
        except (json.JSONDecodeError, TypeError):
            data = {"text": body.group(1) if body else text}
        if outcome.is_error:
            raise ToolError(f"{name} failed inside the script: {data.get('error', text) if isinstance(data, dict) else text}")
        return data


def run_tool_script(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    if ctx.call_tool is None:
        raise ToolError("code mode is not on for this turn")
    script = _Script(ctx, str(args.get("code", "")))
    error = ""
    try:
        script.run()
    except ToolError as exc:
        error = str(exc)
    except (TypeError, ValueError, ZeroDivisionError, AttributeError, KeyError, IndexError, OverflowError) as exc:
        error = f"{type(exc).__name__}: {exc}"
    out = {"printed": script.printed, "tool_calls": script.called}
    ctx.rec.emit("code.run", "tools", f"Tool script ran {len(script.called)} tool call(s) and printed {len(script.printed)} line(s)"
                 + (": it stopped with an error" if error else ""),
                 "Code mode. The model wrote its steps as one short script; the harness ran it, each tool call passing the tool "
                 "gate as usual. Only what the script printed goes back to the model: the intermediate results stayed out of "
                 "the context, and no extra model call was needed between the steps.",
                 src="toolgate", status="error" if error else "ok",
                 data={"code": script.code[:4000], "tool_calls": script.called, "printed": script.printed, "error": error,
                       "steps": script.steps})
    if error:
        raise ToolError(f"{error}. Printed before it stopped: {script.printed}" if script.printed else error)
    return out


def run_tool_script_tool() -> Tool:
    return Tool("run_tool_script", "Run several tool calls as one short script, when the steps are clear in advance. Write "
                "Python-style code: call tools as functions with named arguments (calculator(expression='2+2')), each "
                "returns its result as a dict; use variables, f-strings, if and for. Only what you print() comes back to "
                "you, so print exactly what you need for the answer. No imports, no while loops.",
                {"type": "object", "properties": {"code": {"type": "string", "description": "the script"}},
                 "required": ["code"], "additionalProperties": False}, run_tool_script)
