"""Skills that improve (versions, drafts the agent writes, lessons from failed calls, your feedback), shared skill
hubs, and memory brought in from other assistants (Claude Code, Codex, Hermes, OpenClaw, notes, pasted text)."""
import io
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from loopwright import cli
from loopwright.config import Options
from loopwright.events import Recorder, read_trace, trace_dir
from loopwright.harness import Agent
from loopwright.memory import importers
from loopwright.memory import skill_learning as sl
from loopwright.memory import skills as sk
from loopwright.memory.consolidation import third_person
from loopwright.server import App, make_handler

STEPS = "1. Call calculator.\n2. Call save_note with the result."


def call(name, args, ok=True, blocked=False, output="{}"):
    return {"name": name, "args": args, "ok": ok, "blocked": blocked, "output": output}


TWO = [call("calculator", {"expression": "0.18 * 2450"}), call("save_note", {"text": "0.18 * 2450 = 441"})]


# ---------------------------------------------------------------- versions
def test_a_changed_skill_becomes_the_next_version_and_the_old_text_is_kept(tmp_path):
    sk.save_skill(tmp_path, "Standup update", "Write a standup.", ["standup"], "Three bullets.")
    path = sk.save_skill(tmp_path, "standup-update", "Write a standup.", ["standup"], "Three bullets.\nAdd risks.")
    assert sk.parse_skill(path).version == 2 and (path.parent / "history" / "v1.md").is_file()
    assert sk.save_skill(tmp_path, "standup-update", "Write a standup.", ["standup "], "Three bullets.\nAdd risks.") == path
    assert sk.parse_skill(path).version == 2                          # nothing changed, so no new version
    versions = sk.history(tmp_path, "standup-update")
    assert [(v["version"], v["live"]) for v in versions] == [(1, False), (2, True)] and versions[0]["body"] == "Three bullets."
    restored = sk.restore_version(tmp_path, "standup-update", 1)
    assert sk.parse_skill(restored).version == 3 and sk.parse_skill(restored).body == "Three bullets."
    assert [v["version"] for v in sk.history(tmp_path, "standup-update")] == [1, 2, 3]
    with pytest.raises(KeyError):
        sk.restore_version(tmp_path, "standup-update", 9)


def test_your_version_of_a_bundled_skill_starts_at_version_2_with_the_bundled_text_kept(tmp_path):
    bundled = sk.find_skill(None, "schedule-meeting")
    path = sk.save_skill(tmp_path, "schedule-meeting", bundled.description, bundled.triggers, bundled.body + "\nAlways add a video link.")
    assert sk.parse_skill(path).version == 2 and "Always add a video link" not in (path.parent / "history" / "v1.md").read_text()
    assert sk.find_skill(tmp_path, "schedule-meeting").to_json(tmp_path)["yours"] is True


# ---------------------------------------------------------------- drafts
def test_a_draft_is_never_loaded_until_approved_and_approval_can_carry_your_edits(tmp_path):
    sk.save_draft(tmp_path, "percent-note", "Percent, then a note.", ["note"], STEPS, {"source": "agent", "tools": ["calculator", "save_note"]})
    assert [s.name for s in sk.load_skills(tmp_path) if s.name == "percent-note"] == []
    assert [d.name for d in sk.load_drafts(tmp_path)] == ["percent-note"]
    path = sk.approve_draft(tmp_path, "percent-note", {"triggers": ["note", "percent"], "body": STEPS + "\n3. Say the result."})
    live = sk.find_skill(tmp_path, "percent-note")
    assert live and live.triggers == ["note", "percent"] and "3. Say the result" in live.body
    assert live.meta["source"] == "agent" and live.tools == ["calculator", "save_note"] and live.version == 1
    assert not sk.load_drafts(tmp_path) and path.is_file()
    sk.save_draft(tmp_path, "percent-note", "Percent, then a note.", ["note", "percent"], STEPS + "\nWatch out: use decimals.",
                  {"refines": "percent-note", "changes": "a lesson"})
    view = sk.draft_view(tmp_path, sk.load_drafts(tmp_path)[0])
    assert view["current"]["version"] == 1 and view["changes"] == "a lesson"
    assert sk.parse_skill(sk.approve_draft(tmp_path, "percent-note")).version == 2
    sk.save_draft(tmp_path, "throwaway", "x.", ["x"], "y", {})
    assert sk.discard_draft(tmp_path, "throwaway") and not sk.discard_draft(tmp_path, "throwaway")
    with pytest.raises(KeyError):
        sk.approve_draft(tmp_path, "throwaway")


# ---------------------------------------------------------------- learning
def test_a_two_tool_turn_proposes_a_draft_written_from_the_trace(tmp_path):
    rec = Recorder()
    out = sl.learn(tmp_path, rec, message="What's 18% of 2450, and save that as a note", reply="441", tool_log=TWO,
                   tainted=False, taint_sources=[], loaded=[], schemas={"calculator": {"properties": {"expression": {}}}})
    assert [d["name"] for d in out] == ["calculate-then-save-note"]
    draft = sk.load_drafts(tmp_path)[0]
    assert draft.tools == ["calculator", "save_note"] and draft.triggers == ["save", "note"]
    assert "Call `calculator` with expression" in draft.body and '"0.18 * 2450"' in draft.body
    assert rec.find("skill.propose")[0].status == "ok" and rec.find("skill.propose")[0].data["by"] == "rules"
    again = Recorder()                              # the same steps again: no second draft while one waits
    assert sl.learn(tmp_path, again, message="What's 3% of 90, and save that as a note", reply="", tool_log=TWO,
                    tainted=False, taint_sources=[], loaded=[], schemas={}) == []
    assert again.find("skill.propose")[0].status == "skip" and len(sk.load_drafts(tmp_path)) == 1


def test_one_tool_or_bookkeeping_tools_are_not_a_procedure(tmp_path):
    rec = Recorder()
    log = [call("calculator", {"expression": "1+1"}), call("remember", {"text": "x"}), call("clock", {})]
    assert sl.learn(tmp_path, rec, message="What's 1+1, remember it", reply="", tool_log=log, tainted=False,
                    taint_sources=[], loaded=[], schemas={}) == []
    assert not rec.find("skill.propose") and not sk.load_drafts(tmp_path)


def test_a_turn_that_read_untrusted_content_teaches_nothing(tmp_path):
    rec = Recorder()
    log = [call("web_search", {"query": "evals"}), call("save_note", {"text": "x"})]
    assert sl.learn(tmp_path, rec, message="Search the web for evals and save that as a note", reply="", tool_log=log,
                    tainted=True, taint_sources=["web search: evals"], loaded=[], schemas={}) == []
    event = rec.find("skill.propose")[0]
    assert event.status == "skip" and "untrusted" in event.title and event.data["tainted_by"] == ["web search: evals"]
    assert not sk.load_drafts(tmp_path)


def test_a_model_writes_the_draft_when_there_is_one_and_rules_take_over_when_it_fails(tmp_path):
    good = lambda prompt: 'Sure.\n{"name": "Percent Note", "description": "Work out a percentage and keep it.", ' \
                          '"triggers": ["percent"], "steps": ["1. Call calculator", "Call save_note"]}'       # noqa: E731
    rec = Recorder()
    sl.learn(tmp_path, rec, message="What's 18% of 2450, and save that as a note", reply="", tool_log=TWO, tainted=False,
             taint_sources=[], loaded=[], schemas={}, small_model=good)
    draft = sk.load_drafts(tmp_path)[0]
    assert draft.name == "percent-note" and draft.triggers == ["percent"] and "1. Call calculator\n2. Call save_note" in draft.body
    assert rec.find("skill.propose")[0].data["by"] == "model"
    sk.discard_draft(tmp_path, "percent-note")
    rec = Recorder()
    sl.learn(tmp_path, rec, message="What's 18% of 2450, and save that as a note", reply="", tool_log=TWO, tainted=False,
             taint_sources=[], loaded=[], schemas={}, small_model=lambda prompt: "no json here")
    assert rec.find("skill.propose")[0].data["by"] == "rules" and "model_error" in rec.find("skill.propose")[0].data


def test_a_used_skill_that_stumbled_gets_a_draft_with_the_fix_and_a_second_lesson_adds_to_it(tmp_path):
    sk.save_skill(tmp_path, "percent-note", "Percent, then a note.", ["note"], STEPS, {"tools": ["calculator", "save_note"]})
    log = [call("calculator", {"expression": "18% of 2450"}, ok=False, output='{"error": "bad expression"}'),
           call("calculator", {"expression": "0.18 * 2450"}), call("save_note", {"text": "441"})]
    rec = Recorder()
    sl.learn(tmp_path, rec, message="What's 18% of 2450, and save that as a note", reply="", tool_log=log, tainted=False,
             taint_sources=[], loaded=["percent-note"], schemas={})
    draft = sk.load_drafts(tmp_path)[0]
    assert draft.meta["refines"] == "percent-note" and draft.meta["version"] == "2"
    assert "Watch out: `calculator` failed on" in draft.body and '"0.18 * 2450"' in draft.body
    assert rec.find("skill.refine")[0].title == "Proposed version 2 of percent-note"
    assert not rec.find("skill.propose")                       # the loaded skill covers this turn's steps
    second = [call("save_note", {"text": ""}, ok=False, output='{"error": "empty"}'), call("save_note", {"text": "96"}),
              call("calculator", {"expression": "0.15 * 640"})]
    sl.learn(tmp_path, Recorder(), message="15% of 640, note it", reply="", tool_log=second, tainted=False,
             taint_sources=[], loaded=["percent-note"], schemas={})
    both = sk.load_drafts(tmp_path)[0]
    assert both.body.count("Watch out") == 2 and both.meta["version"] == "2" and ";" in both.meta["changes"]
    assert sk.find_skill(tmp_path, "percent-note").version == 1        # the live skill is untouched until you approve


def test_a_decline_is_not_a_lesson(tmp_path):
    log = [call("send_message", {"to": "Priya", "body": "a"}, ok=False, blocked=True, output='{"error": "the user declined this action"}'),
           call("send_message", {"to": "Priya", "body": "b"})]
    assert sl._lessons(log) == []


def test_the_same_steps_without_the_skill_loading_propose_new_trigger_words(tmp_path):
    sk.save_skill(tmp_path, "percent-note", "Percent, then a note.", ["percentage"], STEPS, {"tools": ["calculator", "save_note"]})
    rec = Recorder()
    sl.learn(tmp_path, rec, message="What's 18% of 2450, and save that as a note", reply="", tool_log=TWO, tainted=False,
             taint_sources=[], loaded=[], schemas={})
    draft = sk.load_drafts(tmp_path)[0]
    assert draft.meta["refines"] == "percent-note" and draft.triggers == ["percentage", "save", "note"]
    assert rec.find("skill.refine")[0].data["triggers"] == ["save", "note"]


def test_trigger_words_leave_out_names_numbers_and_filler():
    assert sl.trigger_words("What's 18% of 2450, and save that as a note") == ["save", "note"]
    assert sl.trigger_words("Book a catch-up with Priya on Friday") == ["book", "catch-up"]


def test_bad_feedback_with_a_note_becomes_a_draft_revision_of_the_skill_that_was_used(tmp_path):
    sk.save_skill(tmp_path, "percent-note", "Percent, then a note.", ["note"], STEPS, {"tools": ["calculator", "save_note"]})
    trace = {"turn": {"turn_id": "t1", "message": "What's 18% of 2450, and save that as a note"},
             "events": [{"kind": "skills.match", "span": "main", "data": {"loaded": [{"name": "percent-note"}]}},
                        {"kind": "skills.match", "span": "worker-1", "data": {"loaded": [{"name": "web-research"}]}}]}
    out = sl.refine_from_feedback(tmp_path, trace, "  the note should start with today's date  ")
    assert [(d["name"], d["version"], d["by"]) for d in out] == [("percent-note", 2, "rules")]
    assert "From your feedback on" in sk.load_drafts(tmp_path)[0].body and "start with today's date" in sk.load_drafts(tmp_path)[0].body
    model = sl.refine_from_feedback(tmp_path, trace, "add the date", small_model=lambda p: "1. Call clock.\n2. Call calculator.")
    assert model[0]["by"] == "model" and sk.load_drafts(tmp_path)[0].body.startswith("1. Call clock")
    assert sl.refine_from_feedback(tmp_path, trace, "   ") == []


def test_the_harness_proposes_after_a_real_turn_and_logs_skill_use(tmp_path):
    agent = Agent(home=tmp_path)
    options = Options.from_dict({"provider": "scripted", "fast": True})
    first = agent.run_turn("What's 18% of 2450, and save that as a note", options=options)
    assert [e.status for e in first.events if e.kind == "skill.propose"] == ["ok"]
    sk.approve_draft(tmp_path, "calculate-then-save-note")
    second = agent.run_turn("What's 15% of 640, and save that as a note", options=options)
    assert any(e.kind == "skills.match" and e.status == "ok" for e in second.events)
    assert not [e for e in second.events if e.kind == "skill.propose"]
    stats = agent.store.skill_stats()["calculate-then-save-note"]
    assert stats["uses"] == 1 and stats["ok"] == 1
    agent.store.rate_skill_uses(second.turn_id, "down")
    assert agent.store.skill_stats()["calculate-then-save-note"]["bad"] == 1
    off = agent.run_turn("What's 2% of 50, and save that as a note", options=Options.from_dict({"provider": "scripted", "fast": True, "skill_learning": False}))
    assert not [e for e in off.events if e.kind == "skill.propose"]


# ---------------------------------------------------------------- hubs
def test_the_bundled_hub_lists_reads_installs_and_spots_an_update(tmp_path):
    hub = sk.hub_listing(tmp_path)[0]
    assert hub["id"] == "loopwright" and len(hub["skills"]) >= 6 and not any(r["installed"] for r in hub["skills"])
    fetched = sk.hub_fetch(tmp_path, "loopwright", "meeting-notes")
    assert fetched["findings"] == [] and fetched["source"] == "hub:loopwright" and fetched["current"] is None
    sk.install_skill(tmp_path, fetched)
    row = next(r for r in sk.hub_listing(tmp_path)[0]["skills"] if r["name"] == "meeting-notes")
    assert row["installed"] == 1 and not row["update"]
    with pytest.raises(KeyError):
        sk.hub_fetch(tmp_path, "loopwright", "no-such-skill")
    with pytest.raises(KeyError):
        sk.hub_fetch(tmp_path, "nowhere", "meeting-notes")


def test_publishing_writes_a_hub_folder_another_loopwright_can_install_from(tmp_path):
    mine, theirs, folder = tmp_path / "mine", tmp_path / "theirs", tmp_path / "team-hub"
    sk.save_skill(mine, "percent-note", "Percent, then a note.", ["note"], STEPS, {"tools": ["calculator", "save_note"]})
    out = sk.publish_skill(mine, "percent-note", folder, "Karthik")
    index = json.loads((folder / "index.json").read_text())
    assert index["format"] == "loopwright-skills-hub" and index["skills"][0]["author"] == "Karthik" and out["entry"]["version"] == 1
    sk.add_hub(theirs, str(folder))
    listed = sk.hub_listing(theirs)[1]
    assert listed["id"] == str(folder) and [r["name"] for r in listed["skills"]] == ["percent-note"]
    sk.install_skill(theirs, sk.hub_fetch(theirs, str(folder), "percent-note"))
    sk.save_skill(mine, "percent-note", "Percent, then a note.", ["note"], STEPS + "\n3. Say it.")
    sk.publish_skill(mine, "percent-note", folder, "Karthik")
    row = sk.hub_listing(theirs)[1]["skills"][0]
    assert row["installed"] == 1 and row["version"] == 2 and row["update"]
    update = sk.hub_fetch(theirs, str(folder), "percent-note")
    assert update["current"]["version"] == 1
    assert sk.parse_skill(sk.install_skill(theirs, update)).version == 2 and sk.history(theirs, "percent-note")[0]["version"] == 1
    sk.save_skill(mine, "leaky", "Has a key.", ["key"], "Use the key sk-ant-api03-" + "a" * 40)
    with pytest.raises(ValueError, match="credential"):
        sk.publish_skill(mine, "leaky", folder)
    assert sk.remove_hub(theirs, str(folder)) == sk.hubs(theirs)[:1]


def test_adding_a_hub_needs_https_or_a_real_folder(tmp_path):
    for bad in ("http://example.com/index.json", "ftp://x", str(tmp_path / "missing")):
        with pytest.raises(ValueError):
            sk.add_hub(tmp_path, bad)


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_a_remote_hub_is_read_over_https_and_cannot_point_outside_itself(tmp_path, monkeypatch):
    monkeypatch.setattr("loopwright.tools.builtin._assert_public", lambda host: None)
    files = {
        "https://hub.example/team/index.json": json.dumps({"format": "loopwright-skills-hub", "name": "Team", "skills": [
            {"name": "triage", "path": "skills/triage/SKILL.md", "version": 3, "author": "Ops"},
            {"name": "escape", "path": "../../etc/passwd", "version": 1}]}).encode(),
        "https://hub.example/team/skills/triage/SKILL.md": b"---\nname: triage\ndescription: Sort a bug report.\ntriggers: triage\n---\n1. Read it.\n",
    }
    seen = []

    def opener(request, timeout=10):
        seen.append(request.full_url)
        return FakeResponse(files[request.full_url])
    index = sk.hub_index("https://hub.example/team/index.json", opener)
    assert [r["name"] for r in index["skills"]] == ["triage"]            # the entry pointing outside was dropped
    sk.add_hub(tmp_path, "https://hub.example/team/index.json")
    got = sk.hub_fetch(tmp_path, "https://hub.example/team/index.json", "triage", opener)
    assert got["version"] == 3 and got["author"] == "Ops" and got["body"] == "1. Read it."
    assert seen[-1] == "https://hub.example/team/skills/triage/SKILL.md"
    files["https://hub.example/team/index.json"] = b'{"format": "something-else", "skills": []}'
    listing = sk.hub_listing(tmp_path, opener)
    assert listing[0]["skills"] and "not a skills hub" in listing[1]["error"]       # one bad hub hides nothing else


# ---------------------------------------------------------------- importing memory
FAKE = {
    ".claude/CLAUDE.md": "# How I work\n\n- Always use metric units\n- Keep answers short\n\n```\nnot a fact\n```\n",
    ".claude/projects/-Users-sam-atlas/memory/MEMORY.md": "- [User profile](user_profile.md): who I am\n- [Priya](priya.md): my manager\n",
    ".claude/projects/-Users-sam-atlas/memory/user_profile.md":
        "---\nname: user profile\ndescription: who the user is\ntype: user\n---\nThe user lives in Lisbon and works as a data engineer.\n",
    ".codex/memories/summary.md": "- Prefer Python 3.11 features\n- The user's team ships on Thursdays\n",
    ".hermes/memories/USER.md": "Name: Sam\n§\nPrefers concise answers with code first\n§\nProbably vegetarian\n",
    ".hermes/memories/MEMORY.md": "Card on file: 4111 1111 1111 1111\n§\nMy colleague Priya (PK) prefers async updates over meetings\n",
    ".openclaw/workspace/USER.md": "# USER\n\n- Timezone: Europe/Lisbon\n",
    ".openclaw/workspace/memory/2026-11-10.md": "# 2026-11-10\n\nPlanned the Atlas launch with Priya.\n",
    ".openclaw/workspace/DREAMS.md": "- a dream summary\n",
}


@pytest.fixture
def fakehome(tmp_path):
    home = tmp_path / "home"
    for rel, text in FAKE.items():
        (home / rel).parent.mkdir(parents=True, exist_ok=True)
        (home / rel).write_text(text)
    return home


def test_each_assistant_is_found_in_its_usual_places_and_only_there(fakehome, tmp_path):
    found = {f["source"]: [p["path"].split("/home/", 1)[1] for p in f["files"]] for f in importers.detect(fakehome, env={})}
    assert set(found) == {"claude-code", "codex", "hermes", "openclaw"}
    assert ".claude/projects/-Users-sam-atlas/memory/user_profile.md" in found["claude-code"]
    assert ".openclaw/workspace/memory/2026-11-10.md" in found["openclaw"]
    elsewhere = tmp_path / "codex-home" / "memories"
    elsewhere.mkdir(parents=True)
    (elsewhere / "a.md").write_text("- Likes tea\n")
    moved = next(f for f in importers.detect(fakehome, env={"CODEX_HOME": str(tmp_path / "codex-home")}) if f["source"] == "codex")
    assert [p["path"] for p in moved["files"]] == [str(elsewhere / "a.md")]


def test_each_format_is_read_into_facts_with_the_right_subject(fakehome):
    claude = importers.read_paths([fakehome / ".claude"])
    entries, episodes, skipped = importers.parse("claude-code", claude)
    texts = {(e.text, e.subject) for e in entries}
    assert ("Always use metric units", "preferences") in texts and ("Keep answers short", "preferences") in texts
    assert ("The user lives in Lisbon and works as a data engineer", "user") in texts
    assert skipped.get("an index that points at other files (they are read instead)") == 1 and skipped.get("code, tables and comments")
    hermes, _, _ = importers.parse("hermes", importers.read_paths([fakehome / ".hermes" / "memories"]))
    assert [e.text for e in hermes] == ["Card on file: 4111 1111 1111 1111", "My colleague Priya (PK) prefers async updates over meetings",
                                        "Name: Sam", "Prefers concise answers with code first", "Probably vegetarian"]
    oc_entries, oc_episodes, oc_skipped = importers.parse("openclaw", importers.read_paths([fakehome / ".openclaw" / "workspace"]))
    assert [(e.day, e.summary) for e in oc_episodes] == [("2026-11-10", "Planned the Atlas launch with Priya")]
    assert oc_skipped.get("summaries kept for human review (DREAMS.md)") == 1 and [e.text for e in oc_entries] == ["Timezone: Europe/Lisbon"]
    pasted, _, _ = importers.parse("chatgpt", [("pasted.txt", "Lives in Austin.\nok\n- [inferred] Likes jazz\n")])
    assert [(e.text, e.provenance) for e in pasted] == [("Lives in Austin", "imported"), ("Likes jazz", "inferred")]
    notes, _, _ = importers.parse("notes", [("people/maya.md", "---\naliases: [May]\n---\n- Sister, lives in Leeds\n")])
    assert (notes[0].subject, notes[0].kind, notes[0].name, notes[0].aliases) == ("maya", "person", "Maya", ["May"])
    with pytest.raises(ValueError):
        importers.parse("nobody", [])


def test_lines_are_turned_into_sentences_the_memory_pass_reads():
    entry = importers.Entry
    assert importers._sentence(entry("The user lives in Lisbon", "f", 1, "user")) == "I live in Lisbon"
    assert importers._sentence(entry("Timezone: Europe/Lisbon", "f", 1, "user")) == "My timezone is Europe/Lisbon"
    assert importers._sentence(entry("Name: Sam", "f", 1, "")) == "My name is Sam"
    assert importers._sentence(entry("Probably vegetarian", "f", 1, "")) == "I am probably vegetarian"
    assert importers._sentence(entry("Role: manager", "f", 1, "maya", "person", "Maya")) == "Maya's role is manager"
    assert importers._sentence(entry("Prefers tea", "f", 1, "maya", "person", "Maya")) == "Maya prefers tea"
    assert importers._sentence(entry("Sister, lives in Leeds", "f", 1, "maya", "person", "Maya")) == "My sister Maya lives in Leeds"
    assert third_person("work as a data engineer") == "works as a data engineer" and third_person("currently study law") == "currently studies law"
    assert third_person("have two cats") == "has two cats" and third_person("can drive") == "can drive"


def test_chatgpt_memories_written_about_you_are_filed_as_you(tmp_path):
    agent = Agent(home=tmp_path)
    pasted = "Lives in Austin\nIs a software engineer at Acme\nHas a dog named Max\nPrefers concise answers\nWorking on the Atlas migration\n"
    rows = importers.run(tmp_path, agent.store, "chatgpt", [("pasted.txt", pasted)])["rows"]
    assert [(r["action"], r["text"], r["subject"]) for r in rows] == [
        ("ADD", "User lives in Austin", "user"), ("ADD", "User is a software engineer at Acme", "user"),
        ("ADD", "User has a dog named Max", "user"), ("ADD", "User prefers concise answers", "preferences"),
        ("ADD", "Working on the Atlas migration", "atlas-migration")]


def test_the_preview_changes_nothing_and_the_import_is_recorded_like_a_turn(fakehome, tmp_path):
    agent = Agent(home=tmp_path / "lw")
    files = importers.read_paths([fakehome / ".hermes" / "memories"])
    preview = importers.run(agent.home, agent.store, "hermes", files)
    assert not preview["commit"] and agent.store.facts(include_pending=True) == [] and not list(trace_dir(agent.home).glob("*.jsonl"))
    actions = {(r["action"], r["text"]) for r in preview["rows"]}
    assert ("DROP", "[redacted]") in actions and ("HOLD", "User is vegetarian") in actions
    assert ("ALIAS", "Priya is also called PK") in actions and ("ADD", "User's name is Sam") in actions
    done = importers.run(agent.home, agent.store, "hermes", files, commit=True)
    assert done["counts"] == preview["counts"] and done["turn_id"]
    trace = read_trace(trace_dir(agent.home) / f"{done['turn_id']}.jsonl")
    kinds = [e["kind"] for e in trace["events"]]
    assert kinds[0] == "memory.import" and "consolidate.resolve" in kinds and kinds[-2:] == ["memory.files", "trace.write"]
    assert trace["turn"]["provider"] == "import" and trace["end"]["receipt"]["cost_usd"] == 0.0
    fact = next(f for f in agent.store.facts() if "Sam" in f["text"])
    assert fact["provenance"] == "imported" and fact["source"] == f"import:{done['turn_id']}"
    assert next(f for f in agent.store.pending_facts() if "vegetarian" in f["text"])["provenance"] == "inferred"
    assert not any("4111" in f["text"] for f in agent.store.facts(include_superseded=True, include_pending=True))
    assert agent.store.subject("priya")["aliases"] == ["PK"] and (agent.home / "memory" / "people" / "priya.md").is_file()
    again = importers.run(agent.home, agent.store, "hermes", files, commit=True)       # importing twice adds nothing
    assert again["counts"]["ADD"] == 0 and again["counts"]["NOOP"] >= 3
    oc = importers.run(agent.home, agent.store, "openclaw", importers.read_paths([fakehome / ".openclaw" / "workspace"]), commit=True)
    assert oc["episodes"] == 1 and any(e["day"] == "2026-11-10" for e in agent.store.episodes())


# ---------------------------------------------------------------- the server and the command line
@pytest.fixture
def srv(tmp_path, monkeypatch):
    monkeypatch.setenv("LOOPWRIGHT_PROVIDER", "scripted")
    app = App(tmp_path / "srv")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def ask(path, body=None, method=None):
        request = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                         method=method or ("POST" if body is not None else "GET"),
                                         headers={"content-type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.loads(response.read().decode())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode())

    def chat(message):
        request = urllib.request.Request(base + "/api/chat", data=json.dumps({"message": message, "session": "s", "options": {"fast": True}}).encode(),
                                         headers={"content-type": "application/json"})
        with urllib.request.urlopen(request, timeout=30) as response:
            rows = [json.loads(line[6:]) for line in response.read().decode().split("\n\n") if line.startswith("data: ")]
        return next(r for r in rows if r["type"] == "done")

    yield app, ask, chat
    httpd.shutdown()


def test_drafts_versions_stats_and_hubs_over_the_api(srv):
    app, ask, chat = srv
    done = chat("What's 18% of 2450, and save that as a note")
    page = ask("/api/skills")[1]
    assert [d["name"] for d in page["drafts"]] == ["calculate-then-save-note"] and page["drafts"][0]["from_turn"] == done["turn_id"]
    assert ask("/api/memory")[1]["drafts"] == 1
    assert ask("/api/skills/drafts/calculate-then-save-note/approve", {"edits": {"triggers": ["note", "percent"]}})[1]["version"] == 1
    assert ask("/api/skills/drafts/calculate-then-save-note/approve", {})[0] == 404
    used = chat("What's 15% of 640, and save that as a note")
    mine = next(s for s in ask("/api/skills")[1]["skills"] if s["name"] == "calculate-then-save-note")
    assert mine["source"] == "agent" and mine["stats"]["uses"] == 1 and mine["triggers"] == ["note", "percent"]
    rated = ask("/api/feedback", {"turn_id": used["turn_id"], "rating": "down", "note": "start the note with the date"})[1]
    assert rated["skills"] == ["calculate-then-save-note"] and rated["drafts"][0]["version"] == 2
    assert next(s for s in ask("/api/skills")[1]["skills"] if s["name"] == "calculate-then-save-note")["stats"]["bad"] == 1
    assert ask("/api/skills/drafts/calculate-then-save-note/discard", {})[1]["ok"] is True
    assert ask("/api/skills", {"name": "calculate-then-save-note", "description": "Percent, then a note.",
                               "triggers": ["note"], "body": "Changed."})[1]["ok"]
    versions = ask("/api/skills/history/calculate-then-save-note")[1]["versions"]
    assert [v["version"] for v in versions] == [1, 2]
    assert ask("/api/skills/restore/calculate-then-save-note", {"version": 1})[1]["version"] == 3
    assert ask("/api/skills/restore/calculate-then-save-note", {"version": 7})[0] == 400
    hub = ask("/api/skills/hub")[1]["hubs"][0]
    assert hub["id"] == "loopwright" and any(r["name"] == "bug-report" for r in hub["skills"])
    fetched = ask("/api/skills/hub/fetch", {"hub": "loopwright", "name": "bug-report"})[1]
    assert fetched["findings"] == [] and ask("/api/skills/install", {"skill": fetched})[1]["version"] == 1
    assert ask("/api/skills/hub/fetch", {"hub": "loopwright", "name": "nope"})[0] == 400
    assert ask("/api/skills/hub/add", {"where": "http://insecure.example"})[0] == 400
    folder = app.home / "team-hub"
    assert ask("/api/skills/publish", {"name": "calculate-then-save-note", "folder": str(folder), "author": "Sam"})[1]["ok"]
    assert len(ask("/api/skills/hub/add", {"where": str(folder)})[1]["hubs"]) == 2
    assert ask("/api/skills/drafts/nothing", method="DELETE")[1]["ok"] is False


def test_importing_over_the_api_previews_then_commits_and_can_be_replayed(srv):
    app, ask, chat = srv
    sources = ask("/api/memory/import/sources")[1]
    assert {s["id"] for s in sources["sources"]} >= {"claude-code", "codex", "hermes", "openclaw", "notes", "chatgpt"}
    body = {"source": "chatgpt", "text": "Lives in Austin\nProbably vegetarian\nMy card is 4111 1111 1111 1111"}
    preview = ask("/api/memory/import", body)[1]
    assert not preview["commit"] and preview["counts"]["ADD"] == 1 and preview["counts"]["HOLD"] == 1 and preview["counts"]["DROP"] == 1
    assert app.agent.store.facts(include_pending=True) == []
    done = ask("/api/memory/import", {**body, "commit": True})[1]
    assert done["commit"] and "Imported from ChatGPT" in done["reply"]
    assert ask(f"/api/runs/{done['turn_id']}")[1]["turn"]["provider"] == "import"
    assert any(r["action"] == "HOLD" for r in done["rows"]) and len(ask("/api/memory")[1]["review"]) == 1
    files = {"source": "notes", "commit": True, "files": [{"name": "people/maya.md", "text": "- My sister, lives in Leeds\n"},
                                                          {"name": "people/jo.md", "text": "- Colleague\n- Prefers tea\n"}]}
    imported = ask("/api/memory/import", files)[1]
    rows = {(r["action"], r["text"]) for r in imported["rows"]}
    assert ("HOLD", "Maya is the user's sister") in rows and ("ADD", "Maya lives in Leeds") in rows   # family ties: your OK first
    assert ("ADD", "Jo is the user's colleague") in rows and ("ADD", "Jo prefers tea") in rows
    assert ask("/api/memory/import", {"source": "nowhere", "text": "x"})[0] == 400
    assert ask("/api/memory/import", {"source": "text"})[0] == 400
    exported = ask("/api/memory/export")[1]
    assert ask("/api/memory/import", {"source": "loopwright", "data": exported})[1]["merged"]["skipped"] >= 1


def test_the_command_line_imports_with_a_preview_and_manages_drafts(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LOOPWRIGHT_HOME", str(tmp_path / "lw"))
    notes = tmp_path / "notes.txt"
    notes.write_text("Lives in Porto\nPrefers short answers\n")
    monkeypatch.setattr("builtins.input", lambda prompt="": "n")
    assert cli.main(["memory", "import", str(notes), "--from", "text"]) == 1
    out = capsys.readouterr().out
    assert "nothing is written yet" in out and "Nothing was imported." in out
    assert cli.main(["memory", "import", str(notes), "--from", "text", "--yes"]) == 0
    assert "Replay it step by step: loopwright replay" in capsys.readouterr().out
    agent = Agent(home=tmp_path / "lw")
    assert any("Porto" in f["text"] for f in agent.store.facts())
    agent.run_turn("What's 18% of 2450, and save that as a note", options=Options.from_dict({"provider": "scripted", "fast": True}))
    assert cli.main(["skills", "drafts"]) == 0 and "loopwright skills approve calculate-then-save-note" in capsys.readouterr().out
    assert cli.main(["skills", "approve", "calculate-then-save-note"]) == 0
    assert cli.main(["skills", "history", "calculate-then-save-note"]) == 0
    assert cli.main(["skills", "hub", "install", "loopwright", "weekly-review", "--yes"]) == 0
    capsys.readouterr()
    assert cli.main(["skills"]) == 0
    listed = capsys.readouterr().out
    assert "calculate-then-save-note" in listed and "weekly-review" in listed and "hub:loopwright" in listed
