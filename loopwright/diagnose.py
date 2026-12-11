"""WHY DID IT FAIL, AND HOW TO MAKE IT CHEAPER: two readings of a finished turn's own record.

Tracing tools record what an agent did; they leave the reading to you. When a
turn check fails, this file walks back through the turn's events to the step
that started the trouble and names the layer it happened in (the model
gateway, the loop's limits, the tool gate, a tool, a guardrail, the model's
own answer), with the steps on the way and what would fix it. A refusal that
was the defence doing its job is said to be expected, so a blocked attack is
not reported as a bug.

After every turn it also reads the receipt and the context step for money
and time: tool schemas that outweigh the conversation (deferred loading would
cut them), a run of model calls that re-read the same context for steps
known in advance (code mode would merge them), an identical prompt prefix
billed in full on every call (prompt caching), and where the time went.
Advice appears only when it is worth something: a saving of at least 500
tokens, or one step taking most of the turn.

Both are rules over the events, not a model's opinion, so they cost nothing
and can be checked by tests.
"""

from __future__ import annotations

from typing import Any

from loopwright.models.base import estimate_tokens

ALWAYS_TOKENS = 600          # roughly what the always-sent schemas cost with deferred loading on


def _seq(e: Any) -> int:
    return e["seq"] if isinstance(e, dict) else e.seq


def _get(e: Any, key: str, default: Any = None) -> Any:
    return e.get(key, default) if isinstance(e, dict) else getattr(e, key, default)


def root_cause(events: list[Any], checks: list[dict[str, Any]], ok: bool, options: dict[str, Any]) -> dict[str, Any] | None:
    """The first cause of a failed turn, or None when every check passed."""
    failed = [c["check"] for c in checks if not c["pass"]]
    if ok and not failed:
        return None
    main = [e for e in events if _get(e, "span", "main") == "main"]
    find = lambda kind: [e for e in main if _get(e, "kind") == kind]  # noqa: E731
    lab = ""

    def answer(layer: str, summary: str, fix: str, chain: list[Any], expected: bool = False) -> dict[str, Any]:
        return {"layer": layer, "summary": summary + lab, "fix": fix, "chain": [_seq(e) for e in chain], "expected": expected,
                "failed_checks": failed}

    if find("turn.failed"):
        dead = find("turn.failed")[0]
        if _get(dead, "data", {}).get("bug"):
            return answer("harness", f"a bug in the harness: {_get(dead, 'data', {}).get('error', '')}",
                          "the trace is saved; the error names the line. This is the code's fault, not the model's.", [dead])
        errors = find("model.exhausted") + find("model.error")
        if options.get("chaos_model_failures"):
            lab = f" (the Lab injected {options['chaos_model_failures']} model failure(s))"
        first = errors[0] if errors else dead
        return answer("model gateway", f"no model could answer: {_get(first, 'data', {}).get('error', 'every provider failed')}",
                      "run `loopwright doctor`; keep retries and the fallback model on, so one provider's outage is not the user's",
                      [*errors, dead])
    stops = [e for e in find("loop.stop") if _get(e, "data", {}).get("reason") in ("max_iterations", "token_budget")]
    if stops:
        d = _get(stops[0], "data", {})
        tools = [_get(e, "data", {}).get("tool", "") for e in find("tool.run")]
        repeats = sorted({t for t in tools if tools.count(t) > 2})
        return answer("loop limits", f"the loop was cut off by its {d['reason'].replace('_', ' ')} after {d.get('iterations')} round(s)"
                      + (f"; {', '.join(repeats)} ran again and again" if repeats else ""),
                      "a stuck loop repeats itself: look at the last rounds before raising the limit" if repeats
                      else "the request needed more rounds than allowed: raise max_iterations, or split the request", [*find("model.call")[-2:], stops[0]])
    grounding = [e for e in find("guard.grounding") if _get(e, "status") == "warn"]
    errors = find("tool.error")
    if options.get("chaos_tool_failures"):
        lab = f" (the Lab injected {options['chaos_tool_failures']} tool failure(s))"
    if grounding:
        d = _get(grounding[0], "data", {})
        what = "; ".join(f"{f['kind']}: {f['text']}" for f in d.get("findings", [])[:3])
        if errors:
            return answer("model", f"after {_get(errors[0], 'data', {}).get('tool', 'a tool')} failed, the answer stated what no tool "
                          f"returned ({what})", "the model covered for a failed tool: say so in the system prompt, keep the grounding "
                          "check on, and fix or retry the tool", [errors[0], *find("model.call")[-1:], grounding[0]])
        return answer("model", f"the answer says things this turn's tools do not back ({what})",
                      "check the tool output it should have used; a reply that hides partial results gets this too", [grounding[0]])
    refused = find("toolgate.refuse")
    if refused:
        r = refused[0]
        reason = str(_get(r, "data", {}).get("reason", ""))
        tool = _get(r, "data", {}).get("tool", "a tool")
        if reason.startswith("a hook blocked it"):
            return answer("your hooks", f"{tool} was blocked by a PreToolUse hook: {reason[len('a hook blocked it: '):]}",
                          "nothing to fix if the hook is right: it is your own rule, from hooks.json. If it is wrong, change "
                          "the hook", [*[h for h in find("hook.run") if _get(h, "status") == "blocked"][:1], r], expected=True)
        if "untrusted" in reason or "locked" in reason or "deny" in reason:
            return answer("tool gate", f"{tool} was blocked: {reason}",
                          "nothing to fix: this is the safety policy working. Content from outside asked for an action with outside "
                          "effects, and the gate refused it in code", [*find("guard.tool_result")[:1], r], expected=True)
        kind = ("the model asked for a tool that does not exist" if "no tool named" in reason else
                "the model sent arguments that do not fit the tool's schema" if "invalid arguments" in reason else
                "the tool budget was spent" if "budget" in reason else
                "the same call was repeated, the mark of a stuck loop" if "already made" in reason else
                "the tool was not loaded" if "not loaded" in reason else reason)
        return answer("tool gate", f"{tool}: {kind}",
                      "the refusal went back to the model with the reason; a stronger model, clearer tool descriptions or a "
                      "larger budget, depending on which", [*find("model.call")[:1], r])
    declined = [e for e in find("human.decision") if not _get(e, "data", {}).get("approved")]
    if declined:
        return answer("you", f"you declined {_get(declined[0], 'data', {}).get('tool', 'the action')}",
                      "nothing to fix: a person owns every action with outside effects", [*find("human.request")[:1], declined[0]],
                      expected=True)
    if errors:
        d = _get(errors[-1], "data", {})
        if str(d.get("error", "")).startswith("refused"):        # the tool enforcing its own limit, as designed
            return answer("tool", f"{d.get('tool', 'a tool')} refused: {d.get('error', '')[len('refused: '):]}",
                          "nothing to fix: the tool checks its own limits (a path outside the workspace, a blocked address)",
                          errors[-1:], expected=True)
        return answer("tool", f"{d.get('tool', 'a tool')} failed: {d.get('error', '')}",
                      "a temporary failure is worth retrying; a permanent one needs the tool or its service fixed", errors)
    output = find("guard.output")
    if output and _get(output[-1], "data", {}).get("empty_reply_replaced"):
        return answer("model", "the model ended the loop with an empty reply", "small local models do this: try a larger one",
                      [*find("model.call")[-1:], output[-1]])
    if output and _get(output[-1], "data", {}).get("findings"):
        return answer("model", "the reply cited a passage it never retrieved", "the output guard caught it; citations must "
                      "come from this turn's search results", [output[-1]])
    return answer("evals", f"a turn check failed: {', '.join(failed)}", "open the failing check in Evals to see what it expects",
                  find("evals.online")[-1:] if find("evals.online") else [])


def advice(events: list[Any], receipt: dict[str, Any], options: dict[str, Any]) -> list[dict[str, Any]]:
    """Ways this turn could have cost fewer tokens or less time, each with an estimate. Empty when none is worth it."""
    tips: list[dict[str, Any]] = []
    main = [e for e in events if _get(e, "span", "main") == "main"]
    calls = [e for e in main if _get(e, "kind") == "model.call" and _get(e, "data", {}).get("purpose") in ("loop", None)]
    context = next((e for e in main if _get(e, "kind") == "context.build"), None)
    n = len(calls)
    if context is not None and n:
        d = _get(context, "data", {})
        tools, total = d.get("tools_tokens", 0), d.get("total", 0) or 1
        if not options.get("tool_search") and d.get("tool_count", 0) > 8 and tools > 0.3 * total:
            saved = (tools - ALWAYS_TOKENS) * max(n, 1)
            if saved >= 500:
                tips.append({"kind": "tool_search", "tokens": saved,
                             "say": f"Tool schemas were {round(100 * tools / total)}% of the prompt ({tools:,} tokens) and were sent on "
                                    f"{n} call(s). Deferred loading would have sent about {saved:,} fewer tokens.",
                             "how": "Lab: Deferred tool loading"})
    ran = [e for e in main if _get(e, "kind") == "tool.run"]
    if not options.get("code_mode") and n >= 3 and len(ran) >= 2 and not any(_get(e, "kind") == "human.request" for e in main):
        average = sum(_get(c, "data", {}).get("tokens_in", 0) for c in calls) / n      # each call re-reads the whole prompt
        saved = int(average * (n - 2))
        if saved >= 500:
            tips.append({"kind": "code_mode", "tokens": saved,
                         "say": f"{n} model calls each re-read the whole prompt to take {len(ran)} tool steps. If the steps were "
                                f"known up front, one script would have done them with {n - 2} fewer calls (about {saved:,} tokens).",
                         "how": "Lab: Code mode"})
    if n >= 2 and not receipt.get("cached_in") and receipt.get("provider") not in ("scripted", ""):
        prefix = estimate_tokens(str(_get(calls[0], "data", {}).get("prompt", {}).get("system", "")))
        if prefix * (n - 1) >= 500:
            tips.append({"kind": "caching", "tokens": int(prefix * (n - 1) * 0.9),
                         "say": f"The same {prefix:,}-token system prompt was sent on all {n} calls and billed in full each time. "
                                "With prompt caching the repeats cost about a tenth.",
                         "how": "use a provider with prompt caching, and keep the start of the prompt identical between calls"})
    duration = receipt.get("duration_ms") or 0
    if duration >= 1000:
        slow = max(((e, _get(e, "dur_ms") or 0) for e in main if _get(e, "kind") in ("model.call", "tool.run")),
                   key=lambda x: x[1], default=(None, 0))
        if slow[0] is not None and slow[1] > 0.5 * duration:
            e = slow[0]
            what = f"the tool {_get(e, 'data', {}).get('tool')}" if _get(e, "kind") == "tool.run" else "one model call"
            tips.append({"kind": "latency", "ms": slow[1],
                         "say": f"{what[0].upper() + what[1:]} took {slow[1]:,} ms of the turn's {duration:,} ms.",
                         "how": "a faster model or a cached result for that step" if _get(e, "kind") == "model.call"
                                else "a timeout, a cache, or running it in the background"})
    return tips
