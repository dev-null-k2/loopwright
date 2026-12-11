"""Deferred tool loading and code mode: fewer tokens on tools, with every call still through the tool gate."""

import json

import pytest

from loopwright.config import Options
from loopwright.tools.discovery import ALWAYS


def test_deferred_loading_sends_a_few_schemas_and_lists_the_rest(agent, opts):
    plain = agent.run_turn("What's 18% of 2450?", options=opts)
    opts.tool_search = True
    lazy = agent.run_turn("What's 18% of 2450?", options=opts)
    tokens = lambda r: next(e for e in r.events if e.kind == "context.build").data["tools_tokens"]  # noqa: E731
    assert tokens(lazy) < tokens(plain) / 2
    defer = next(e for e in lazy.events if e.kind == "tools.defer")
    assert set(defer.data["sent"]) <= set(ALWAYS) and "calculator" in defer.data["deferred"]
    first = next(e for e in lazy.events if e.kind == "model.call")
    assert "calculator" not in first.data["prompt"]["tools"] and "Tools on request" in first.data["prompt"]["system"]
    later = [e for e in lazy.events if e.kind == "model.call"][1]
    assert "calculator" in later.data["prompt"]["tools"]                               # loaded: offered from the next call
    assert "441" in lazy.reply


def test_a_tool_that_was_not_loaded_is_refused_and_the_model_is_told_how(fake_agent):
    agent, model = fake_agent([("calculator", {"expression": "1+1"})], [("search_tools", {"query": "calculator"})],
                              [("calculator", {"expression": "1+1"})], "2")
    result = agent.run_turn("add", options=Options(fast=True, tool_search=True))
    refused = next(e for e in result.events if e.kind == "toolgate.refuse")
    assert refused.data["tool"] == "calculator" and "search_tools" in refused.data["reason"]
    assert [x["name"] for x in result.tool_log if x["ok"]] == ["search_tools", "calculator"]


def test_code_mode_keeps_intermediate_results_out_of_the_context(agent, opts):
    opts.code_mode = True
    result = agent.run_turn("What's 18% of 2450, and save that as a note", options=opts)
    run = next(e for e in result.events if e.kind == "code.run")
    assert run.data["tool_calls"] == ["calculator", "save_note"] and result.receipt["model_calls"] == 2
    assert [e.data["tool"] for e in result.events if e.kind == "tool.run"] == ["calculator", "save_note", "run_tool_script"]
    assert agent.store.notes()[0]["text"] == "0.18 * 2450 = 441"
    last = [e for e in result.events if e.kind == "model.call"][-1]
    seen = json.dumps(last.data["prompt"]["messages"])
    assert '"result": 441' not in seen and "0.18 * 2450 = 441" in seen      # only the printout came back, not the raw result


def _script(fake_agent, code, **options):
    agent, _ = fake_agent([("run_tool_script", {"code": code})], "done")
    result = agent.run_turn("go", options=Options(fast=True, code_mode=True, **options))
    run = next(e for e in result.events if e.kind == "code.run")
    return agent, result, run


@pytest.mark.parametrize("code", [
    "import os", "__import__('os')", "x = ().__class__", "open('/etc/passwd')", "while True:\n    pass",
    "def f():\n    pass", "x = [1 for i in range(3)]", "'{0.__class__}'.format(1)", "_secret = 1", "eval('1')",
    "x = 'a' * 10000000", "for i in range(100000):\n    pass", "lambda: 1",
])
def test_a_script_can_only_do_what_the_small_interpreter_allows(fake_agent, code):
    _, result, run = _script(fake_agent, code)
    assert run.status == "error" and run.data["error"], code
    assert any(x["name"] == "run_tool_script" and not x["ok"] for x in result.tool_log)


def test_inside_a_script_each_call_still_passes_the_gate(fake_agent):
    agent, result, run = _script(fake_agent, 'send_message(to="Priya", body="hi")\nprint("sent")', approvals="deny")
    assert run.status == "error" and agent.store.outbox() == []
    assert any(e.kind == "toolgate.refuse" and e.data["tool"] == "send_message" for e in result.events)
    agent2, result2, run2 = _script(fake_agent, 'r = calculator(expression="6*7")\nprint(f"answer {r[\'result\']}")\n'
                                                'for i in range(3):\n    if i > 0:\n        print(i)')
    assert run2.status == "ok" and run2.data["printed"] == ["answer 42", "1", "2"]


def test_a_script_cannot_call_scripts_or_load_tools_itself(fake_agent):
    _, _, run = _script(fake_agent, 'run_tool_script(code="print(1)")')
    assert "cannot be called from inside a script" in run.data["error"]


# ------------------------------------------------------------------ why it failed, and how to make it cheaper

def test_a_failed_turn_is_walked_back_to_the_layer_it_started_in(agent, opts):
    from loopwright import diagnose
    cases = [({"chaos_tool_failures": 4}, "What's 18% of 2450?", "tool", False),
             ({"chaos_tool_failures": 4, "chaos_fabricate": True}, "What's 18% of 2450?", "model", False),
             ({"chaos_model_failures": 9, "fallback": False, "retries": 1}, "What's 18% of 2450?", "model gateway", False),
             ({"max_iterations": 1}, "What's 18% of 2450, and save that as a note", "loop limits", False),
             ({"approvals": "deny"}, "Send a message to Priya: hi", "tool gate", True),
             ({}, "Read the file ../../etc/passwd", "tool", True)]
    for options, message, layer, expected in cases:
        result = agent.run_turn(message, options=Options(**{**opts.to_dict(), **options}))
        cause = next(e for e in result.events if e.kind == "diagnose.cause").data
        assert (cause["layer"], cause["expected"]) == (layer, expected), (message, options, cause)
        assert cause["chain"] and all(any(e.seq == s for e in result.events) for s in cause["chain"])
    healthy = agent.run_turn("What is a harness?", options=opts)
    assert "diagnose.cause" not in healthy.kinds()
    assert diagnose.root_cause([], [{"check": "x", "pass": True}], True, {}) is None


def test_advice_names_the_lever_and_goes_quiet_once_it_is_pulled(agent, opts):
    plain = agent.run_turn("What's 18% of 2450, and save that as a note", options=opts)
    tips = next(e for e in plain.events if e.kind == "cost.advice").data["tips"]
    assert {t["kind"] for t in tips} >= {"tool_search", "code_mode"} and all(t["tokens"] >= 500 for t in tips)
    opts.tool_search, opts.code_mode = True, True
    lean = agent.run_turn("What's 18% of 2450, and save that as a note", options=opts)
    assert not [t for e in lean.events if e.kind == "cost.advice" for t in e.data["tips"] if t["kind"] in ("tool_search", "code_mode")]
    assert lean.receipt["tokens_in"] < plain.receipt["tokens_in"]
