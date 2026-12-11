"""The two MCP extensions, on both sides: MCP Apps (a tool names an interface, a ui:// page that a host draws in a
sandboxed frame) and Tasks (a long tools/call comes back as a task the client polls, and can stop to ask a question)."""

import json
import threading
import time
import urllib.request

import pytest

from loopwright import mcp_server
from loopwright.config import Options
from loopwright.mcp_server import APP_MIME, APP_URI, TASKS_EXT, Server
from loopwright.tools import mcp_client

MODERN = {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}
WITH_TASKS = {**MODERN, "io.modelcontextprotocol/clientCapabilities": {"extensions": {TASKS_EXT: {}}}}


def rpc(server, method, params=None, meta=MODERN, rid=1):
    return server.handle({"jsonrpc": "2.0", "id": rid, "method": method, "params": {**(params or {}), "_meta": meta}})


def wait_for(server, task_id, statuses, meta=WITH_TASKS, limit=30):
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        task = rpc(server, "tasks/get", {"taskId": task_id}, meta)["result"]
        if task["status"] in statuses:
            return task
        time.sleep(0.05)
    raise AssertionError(f"task stayed {task['status']}")


# ------------------------------------------------------------------ the server: an interface
def test_the_ask_and_trace_tools_name_an_interface_the_server_serves():
    server = Server()
    tools = {t["name"]: t for t in rpc(server, "tools/list")["result"]["tools"]}
    assert tools["loopwright_ask"]["_meta"]["ui"]["resourceUri"] == APP_URI == tools["loopwright_trace"]["_meta"]["ui"]["resourceUri"]
    assert rpc(server, "resources/list")["result"]["resources"][0]["mimeType"] == APP_MIME
    page = rpc(server, "resources/read", {"uri": APP_URI})["result"]["contents"][0]
    assert page["mimeType"] == APP_MIME and "ui/initialize" in page["text"] and '<script type="application/json" id="run">null</script>' in page["text"]
    assert rpc(server, "resources/read", {"uri": "ui://other"})["error"]["code"] == -32002
    discovered = rpc(server, "server/discover")["result"]["capabilities"]
    assert TASKS_EXT in discovered["extensions"] and "resources" in discovered


def test_a_call_carries_the_run_for_the_interface():
    server = Server()
    result = rpc(server, "tools/call", {"name": "loopwright_ask", "arguments": {"message": "What's 2 + 2?"}})["result"]
    run = result["structuredContent"]["run"]
    assert result["resultType"] == "complete" and "2 + 2 = **4**" in run["end"]["reply"]
    assert run["events"][0]["kind"] == "gateway.receive" and all("prompt" not in e["data"] for e in run["events"])
    assert run["events"][0]["title"] == "Message received from an MCP client"


# ------------------------------------------------------------------ the server: tasks
def test_a_client_that_handles_tasks_gets_one_and_polls_it_to_the_end():
    server = Server()
    created = rpc(server, "tools/call", {"name": "loopwright_ask", "arguments": {"message": "What's 2 + 2?"}}, WITH_TASKS)["result"]
    assert created["resultType"] == "task" and created["status"] == "working"
    assert {"taskId", "createdAt", "lastUpdatedAt", "ttlMs", "pollIntervalMs"} <= set(created)
    done = wait_for(server, created["taskId"], ("completed",))
    assert done["resultType"] == "complete" and "2 + 2 = **4**" in done["result"]["content"][0]["text"]
    assert done["result"]["structuredContent"]["run"]["end"]["ok"]
    plain = rpc(server, "tools/call", {"name": "loopwright_ask", "arguments": {"message": "hi"}})["result"]     # never unasked
    assert plain["resultType"] == "complete" and "content" in plain


def test_task_methods_need_the_capability_and_a_known_task():
    server = Server()
    missing = rpc(server, "tasks/get", {"taskId": "x"})
    assert missing["error"]["code"] == -32021 and TASKS_EXT in missing["error"]["data"]["requiredCapabilities"]["extensions"]
    assert rpc(server, "tasks/get", {"taskId": "nope"}, WITH_TASKS)["error"]["code"] == -32602
    legacy = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tasks/get", "params": {"taskId": "x"}})
    assert legacy["error"]["code"] == -32021


def test_an_action_that_needs_approval_becomes_a_question_for_the_client(monkeypatch):
    for answer, sent in (({"action": "accept", "content": {"approve": True}}, 1), ({"action": "decline"}, 0)):
        server = Server()
        before = len(server.agent.store.outbox())
        created = rpc(server, "tools/call", {"name": "loopwright_ask", "arguments": {
            "message": "What's 18% of 2450, and send that to Priya"}}, WITH_TASKS)["result"]
        asking = wait_for(server, created["taskId"], ("input_required",))
        (key, question), = asking["inputRequests"].items()
        assert question["method"] == "elicitation/create" and "send_message" in question["params"]["message"]
        assert question["params"]["requestedSchema"]["required"] == ["approve"]
        ack = rpc(server, "tasks/update", {"taskId": created["taskId"], "inputResponses": {key: answer, "stray": {"action": "accept"}}},
                  WITH_TASKS)["result"]
        assert ack["resultType"] == "complete"
        wait_for(server, created["taskId"], ("completed",))
        assert len(server.agent.store.outbox()) - before == sent


def test_a_cancelled_task_stays_cancelled(monkeypatch):
    server = Server()
    created = rpc(server, "tools/call", {"name": "loopwright_ask", "arguments": {
        "message": "What's 18% of 2450, and send that to Priya"}}, WITH_TASKS)["result"]
    wait_for(server, created["taskId"], ("input_required",))
    rpc(server, "tasks/cancel", {"taskId": created["taskId"]}, WITH_TASKS)
    time.sleep(0.3)
    task = rpc(server, "tasks/get", {"taskId": created["taskId"]}, WITH_TASKS)["result"]
    assert task["status"] == "cancelled" and "result" not in task and server.agent.store.outbox() == []


def test_over_http_a_task_request_must_name_the_task_in_its_headers():
    httpd = mcp_server.serve_http(port=0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/mcp"
    try:
        body = {"jsonrpc": "2.0", "id": 1, "method": "tasks/get", "params": {"taskId": "abc", "_meta": WITH_TASKS}}
        request = urllib.request.Request(url, data=json.dumps(body).encode(), headers={
            "Content-Type": "application/json", "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tasks/get", "Mcp-Name": "other"})
        with pytest.raises(urllib.error.HTTPError) as wrong:
            urllib.request.urlopen(request, timeout=10)
        assert json.loads(wrong.value.read())["error"]["code"] == -32020
    finally:
        httpd.shutdown()


# ------------------------------------------------------------------ the client: both, against Loopwright's own server
@pytest.fixture
def borrowed(agent, tmp_path, monkeypatch):
    monkeypatch.setenv("LOOPWRIGHT_HOME", str(tmp_path / "server-home"))       # the server's own agent keeps its own state
    httpd = mcp_server.serve_http(port=0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    (agent.home / "mcp.json").write_text(json.dumps({"servers": {"lw": {"url": f"http://127.0.0.1:{httpd.server_address[1]}/mcp",
                                                                          "trust": "read"}}}))
    agent.load_extensions()
    yield agent
    httpd.shutdown()


def test_the_client_follows_a_task_and_records_the_interface(borrowed):
    result = borrowed.run_turn("Use lw__loopwright_ask for What's 2 + 2?", options=Options(provider="scripted", fast=True))
    tasks = [e.data["event"] for e in result.events if e.kind == "mcp.task"]
    assert tasks == ["created", "completed"] and "2 + 2 = **4**" in result.reply
    app = next(e for e in result.events if e.kind == "mcp.app").data
    assert app["uri"] == APP_URI and app["result"]["structuredContent"]["run"]["end"]["ok"]
    page = mcp_client.OPEN[f"{borrowed.home}::lw"].read_app(APP_URI)
    assert page["mimeType"] == APP_MIME and "ui/initialize" in page["html"]
    with pytest.raises(Exception, match="ui://"):
        mcp_client.OPEN[f"{borrowed.home}::lw"].read_app("https://evil.example/page")


def test_the_client_answers_a_tasks_question_with_no(borrowed):
    result = borrowed.run_turn("Use lw__loopwright_ask for Send a message to Priya: hi", options=Options(provider="scripted", fast=True))
    tasks = [e.data["event"] for e in result.events if e.kind == "mcp.task"]
    assert tasks == ["created", "input_required", "completed"]
    asked = next(e for e in result.events if e.kind == "mcp.task" and e.data["event"] == "input_required")
    assert asked.status == "warn" and asked.data["questions"][0].startswith("approve-")
    assert "declined" in result.reply


def test_the_cockpit_reads_an_interface_through_the_server(server, monkeypatch, tmp_path):
    monkeypatch.setenv("LOOPWRIGHT_HOME", str(tmp_path / "server-home"))
    httpd = mcp_server.serve_http(port=0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    app, call, _ = server
    try:
        (app.home / "mcp.json").write_text(json.dumps({"servers": {"lw": {"url": f"http://127.0.0.1:{httpd.server_address[1]}/mcp"}}}))
        app.agent.load_extensions()
        page = json.loads(call(f"/api/mcp/app?server=lw&uri={urllib.parse.quote(APP_URI)}")[1])
        assert page["mimeType"] == APP_MIME and "ui/initialize" in page["html"]
        status, text = call("/api/mcp/app?server=nope&uri=ui://x")
        assert status == 404
    finally:
        httpd.shutdown()
