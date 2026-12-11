// Memory, Skills and Memory, Import.
//
// Skills: what the agent knows how to do. Each one says where it came from (built in, yours, written by the
// agent, or installed from a hub), which version it is on, and how it has done when used. Skills the agent
// wrote or improved itself wait here as drafts until you approve them, with the change shown line by line.
//
// Import: what another assistant remembers about you, read from its files, previewed against a scratch copy
// of your memory, and only then written.
import { api } from "./api.js";
import { lineDiff } from "./runview.js";
import { h, fmt } from "./util.js";

const state = { editing: null, history: {}, hub: null, preview: null, fetched: null, exported: null, published: null,
                sources: null, payload: null, report: null, done: null, busy: false };

const sourceLabel = (s) => (s.source === "bundled" ? "built in" : s.source === "agent" ? "written by the agent"
  : s.source?.startsWith("hub:") ? `from the ${s.source.slice(4)} hub` : s.source?.startsWith("link:") ? "installed from a link" : "yours");
const asText = (s) => `description: ${s.description}\ntriggers: ${(s.triggers || []).join(", ")}\n\n${s.body}`;
const list = (value) => value.split(",").map((x) => x.trim()).filter(Boolean);
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

// ================================================================ SKILLS
export async function skillsTab(ctx) {
  const s = await api.skills();
  return [
    h("p", { class: "note", style: "margin-bottom:12px" },
      "Procedural memory: how to do things. Every skill's one-line description is always in the prompt; its steps load only when a trigger word appears in the message. ",
      "Skills come from four places: built in, written by you (here, or in chat: \"When I ask for a standup update, always give three bullets\"), installed from a hub, or ",
      h("b", {}, "written by the agent itself"), ". After a turn that took several tools to finish a job, it writes the steps up as a skill; after a skill stumbles, or you mark a reply Bad and say why, it writes a better version. ",
      "Those wait below as drafts: nothing the agent wrote is used until you approve it."),
    drafts(s.drafts, ctx),
    s.quarantined?.length ? quarantine(s.quarantined, ctx) : null,
    h("h2", {}, `Skills (${s.skills.length})`),
    h("div", { class: "skill-list" }, s.skills.map((x) => skillCard(x, ctx))),
    await hubSection(s, ctx),
    transfer(ctx),
    api.static ? null : skillEditor({ name: "", description: "", triggers: [], body: "" }, ctx, true)];
}

function drafts(list_, ctx) {
  if (!list_?.length) {
    return h("div", { class: "editor quiet" }, h("h3", {}, "Drafts the agent wrote"),
      h("p", { class: "hint" }, "None waiting. Try: \"What's 18% of 2450, and save that as a note\". That turn uses two tools, so the agent proposes a skill for it, and the draft appears here."));
  }
  return h("div", { class: "review" },
    h("h2", {}, `${plural(list_.length, "skill draft")} waiting for your OK`),
    h("p", { class: "hint" }, "Written by the agent from what it just did. A draft is never loaded into a prompt: read it, change it if you like, then approve or discard it."),
    list_.map((d) => draftCard(d, ctx)));
}

function quarantine(rows, ctx) {
  return h("div", { class: "review" },
    h("h2", {}, `${plural(rows.length, "skill")} quarantined`),
    h("p", { class: "hint" }, "These kept failing, or you rated their replies Bad, so they stopped loading. Nothing was deleted: release one to load it again, or fix it first."),
    rows.map((q) => h("div", { class: "editor draft-skill" },
      h("div", { class: "row" }, h("h3", {}, q.name), h("span", { class: "badge warn" }, "quarantined")),
      h("p", { class: "hint" }, `Why: ${q.quarantine?.why || "it kept failing"}`,
        q.quarantine?.turn_id && ctx.replayRun ? [" · ", h("button", { class: "linkish", onclick: () => ctx.replayRun(q.quarantine.turn_id) }, "the turn that tripped it")] : null),
      h("details", {}, h("summary", {}, "The steps"), h("pre", { class: "data" }, q.body)),
      api.static ? null : h("div", { class: "row" }, h("button", { onclick: async () => { await api.releaseSkill(q.name); ctx.say(`Released ${q.name}: it loads again.`); } }, "Release it")))));
}

function riskBlock(risk) {
  if (!risk || risk.level === "none") return h("p", { class: "hint pass" }, "Risk scan: nothing found.");
  return h("div", { class: `risk ${risk.level}` },
    h("b", {}, risk.level === "high" ? "Risk scan: read these before approving" : "Risk scan: worth a look"),
    h("ul", {}, risk.findings.map((f) => h("li", {}, f.label, f.excerpt ? h("code", {}, f.excerpt) : null, f.why ? h("span", { class: "hint" }, ` (${f.why})`) : null))));
}

function testBlock(t) {
  if (!t) return null;
  if (t.error) return h("p", { class: "fail" }, t.error);
  if (!t.rows.length) return h("p", { class: "hint" }, `Replay: ${t.note}.`);
  return h("div", {}, h("p", { class: t.passed ? "pass" : "fail" }, `Replayed on earlier requests (outside effects denied): ${t.note}.`),
    h("table", { class: "grid" }, h("thead", {}, h("tr", {}, h("th", {}, "Request"), h("th", { class: "n" }, "Checks before"), h("th", { class: "n" }, "Checks with the draft"), h("th", {}, "Verdict"))),
      h("tbody", {}, t.rows.map((r) => h("tr", {}, h("td", {}, r.message), h("td", { class: "n" }, `${r.before.checks_passed}/${r.before.checks}`),
        h("td", { class: "n" }, `${r.after.checks_passed}/${r.after.checks}`), h("td", { class: r.verdict.startsWith("no worse") ? "pass" : "fail" }, r.verdict))))));
}

function draftCard(d, ctx) {
  const refine = !!d.current, editing = state.editing === `draft:${d.name}`;
  const desc = h("input", { value: d.description, "aria-label": "Description" });
  const trig = h("input", { value: d.triggers.join(", "), "aria-label": "Trigger words" });
  const body = h("textarea", { rows: 9, "aria-label": "Steps" }, d.body);
  const msg = h("span", { class: "hint" });
  const risky = d.risk?.level === "high";
  const confirmBox = h("input", { type: "checkbox", "aria-label": "I read the flagged steps" });
  const approve = async () => {
    const edits = editing ? { description: desc.value, triggers: list(trig.value), body: body.value } : null;
    if (risky && !confirmBox.checked) { msg.textContent = "Tick the box to say you read the flagged steps."; return; }
    const r = await api.approveDraft(d.name, edits, risky && confirmBox.checked);
    if (r.error) { msg.textContent = r.error; return; }
    state.editing = null;
    ctx.say(`Approved: ${r.name} is now version ${r.version}, and loads whenever a message matches it.`);
  };
  const test = async () => {
    msg.textContent = "Replaying earlier requests in scratch copies…";
    state.tests = { ...(state.tests || {}), [d.name]: await api.testDraft(d.name) };
    ctx.show();
  };
  return h("div", { class: "editor draft-skill" },
    h("div", { class: "row" }, h("h3", {}, refine ? `Version ${d.version} of ${d.name}` : `New skill: ${d.name}`),
      h("span", { class: "badge warn" }, "draft"),
      d.from_turn && ctx.replayRun ? h("button", { class: "linkish", onclick: () => ctx.replayRun(d.from_turn) }, "the turn it came from") : null),
    h("p", { class: "hint" }, refine ? `What changes: ${d.changes || "the steps"}` : d.description),
    h("p", { class: "hint" }, d.tools?.length ? `Steps use ${d.tools.join(" then ")}` : "", d.tools?.length ? " · " : "", `Loads on: ${d.triggers.join(", ") || "(no trigger words yet)"}`),
    editing ? [desc, trig, body]
      : refine ? [h("p", { class: "hint" }, `Line by line, against version ${d.current.version}:`), lineDiff(asText(d.current), asText(d))]
        : h("pre", { class: "data" }, d.body),
    riskBlock(d.risk),
    testBlock(state.tests?.[d.name]),
    risky && !api.static ? h("label", { class: "check" }, confirmBox, h("span", {}, " I read the flagged steps")) : null,
    api.static ? null : h("div", { class: "row" },
      h("button", { class: "primary", onclick: approve }, editing ? "Approve with my changes" : "Approve"),
      api.inBrowser ? null : h("button", { onclick: test, title: "Run the requests this skill was used for (or learned from) with and without the draft, in scratch copies, with outside effects denied" }, "Test it first"),
      h("button", { onclick: () => { state.editing = editing ? null : `draft:${d.name}`; ctx.show(); } }, editing ? "Stop editing" : "Edit first"),
      h("button", { onclick: async () => { await api.discardDraft(d.name); ctx.say(`Discarded the draft ${d.name}.`); } }, "Discard"), msg));
}

function skillCard(s, ctx) {
  const st = s.stats || { uses: 0 };
  const open = state.history[s.name];
  return h("div", { class: `editor skill-card ${st.needs_a_look ? "look" : ""}` },
    h("div", { class: "row" }, h("h3", {}, s.name), h("span", { class: "badge" }, `v${s.version}`), h("span", { class: "badge" }, sourceLabel(s)),
      st.needs_a_look ? h("span", { class: "badge warn", title: "At least half its uses failed a check or were marked Bad" }, "needs a look") : null),
    h("p", {}, s.description),
    h("p", { class: "hint" }, `Loads on: ${s.triggers.join(", ") || "(no trigger words)"}`, s.tools?.length ? ` · steps use ${s.tools.join(", ")}` : "",
      s.author ? ` · by ${s.author}` : ""),
    h("p", { class: "hint skill-stats" }, st.uses
      ? [`Used ${plural(st.uses, "time")}: ${st.ok} passed the turn checks, ${st.failed} did not · rated ${st.good} good, ${st.bad} bad`,
         st.last_turn && ctx.replayRun ? [" · ", h("button", { class: "linkish", onclick: () => ctx.replayRun(st.last_turn) }, "last use")] : null]
      : "Not used yet."),
    s.changes ? h("p", { class: "hint" }, `Last change: ${s.changes}`) : null,
    h("div", { class: "row" },
      api.static ? null : h("button", { onclick: () => { state.editing = state.editing === s.name ? null : s.name; ctx.show(); } }, state.editing === s.name ? "Close" : "Edit"),
      s.versions && !api.static ? h("button", { onclick: async () => {
        state.history[s.name] = open ? null : (await api.skillHistory(s.name)).versions; ctx.show();
      } }, open ? "Hide history" : `History (${plural(s.versions + 1, "version")})`) : null,
      s.yours && !api.static ? h("button", { onclick: async () => {
        if (confirm(`Delete the skill ${s.name} and its history?`)) { await api.deleteSkill(s.name); ctx.say(`Deleted ${s.name}.`); }
      } }, "Delete") : null),
    state.editing === s.name ? skillEditor(s, ctx) : h("details", {}, h("summary", {}, "The steps"), h("pre", { class: "data" }, s.body)),
    open ? history(s, open, ctx) : null);
}

function history(s, versions, ctx) {
  const rows = [];
  for (let i = versions.length - 1; i >= 0; i--) {
    const v = versions[i], before = versions[i - 1];
    rows.push(h("div", { class: "version" },
      h("div", { class: "row" }, h("b", {}, `Version ${v.version}`), v.live ? h("span", { class: "badge" }, "in use") : null,
        h("span", { class: "hint" }, v.changes || sourceLabel(v)),
        !v.live && !api.static ? h("button", { class: "linkish", onclick: async () => {
          const r = await api.restoreSkill(s.name, v.version);
          state.history[s.name] = null;
          ctx.say(r.error ? r.error : `Brought back version ${v.version} as version ${r.version}. The one it replaced is kept too.`);
        } }, "Bring this version back") : null),
      before ? lineDiff(asText(before), asText(v)) : h("p", { class: "hint" }, "The first version.")));
  }
  return h("div", { class: "versions" }, h("p", { class: "hint" }, "A change never overwrites a skill: the old text is kept as a numbered version, so you can see how it got here and go back."), rows);
}

function skillEditor(s, ctx, isNew = false) {
  const name = h("input", { value: s.name, placeholder: "name, e.g. standup-update", disabled: !!s.name });
  const desc = h("input", { value: s.description, placeholder: "one line: when to use it" });
  const trig = h("input", { value: (s.triggers || []).join(", "), placeholder: "trigger words, comma separated" });
  const body = h("textarea", { rows: s.name ? 8 : 4, placeholder: "the steps, as you would brief a colleague" }, s.body || "");
  const msg = h("span", { class: "hint" });
  return h("div", { class: isNew ? "editor" : "inline-editor" },
    isNew ? h("h3", {}, "New skill") : null,
    s.name ? null : name, desc, trig, body,
    h("div", { class: "row" },
      h("button", { class: "primary", onclick: async () => {
        const r = await api.saveSkill({ name: name.value, description: desc.value, triggers: list(trig.value), body: body.value }).catch((e) => ({ error: e.message }));
        if (r.error) { msg.textContent = "A skill needs a name, a description and instructions."; return; }
        state.editing = null; ctx.show();
      } }, s.name && !s.yours ? "Save as my version" : "Save"),
      s.name ? h("span", { class: "hint" }, "Saving keeps the current text as a numbered version.") : null, msg));
}

// ---------------------------------------------------------------- hubs: shared collections of skills
async function hubSection(s, ctx) {
  if (!state.hub) state.hub = await api.skillHub().catch((e) => ({ hubs: [], error: e.message }));
  const where = h("input", { placeholder: "https://github.com/<someone>/<repo>/blob/main/index.json, or a folder", "aria-label": "Hub address or folder" });
  const yours = s.skills.filter((x) => x.yours);
  const pick = h("select", { "aria-label": "Skill to publish" }, yours.map((x) => h("option", { value: x.name }, x.name)));
  const folder = h("input", { placeholder: "a hub folder, e.g. ~/code/team-skills", "aria-label": "Hub folder" });
  const author = h("input", { placeholder: "author (optional)", "aria-label": "Author" });
  const p = state.preview;
  return [
    h("h2", {}, "Skill hubs"),
    h("p", { class: "note" }, "A hub is a shared index of skills (an index.json beside one folder per skill, each a SKILL.md other agents can read too). One ships with Loopwright; add your team's by address or folder. ",
      "Reading a hub skill installs nothing: it is shown first, scanned for anything that reads like an instruction to the agent or a credential, and compared with your copy if you have one."),
    state.hub.error ? h("p", { class: "fail-why" }, state.hub.error) : null,
    state.hub.hubs.map((hub) => h("div", { class: "editor" },
      h("div", { class: "row" }, h("h3", {}, hub.name || hub.label), h("span", { class: "hint" }, hub.id === "loopwright" ? "bundled with Loopwright" : hub.where),
        hub.id !== "loopwright" && !api.static ? h("button", { class: "linkish", onclick: async () => { await api.hubRemove(hub.where); state.hub = null; ctx.show(); } }, "Remove") : null),
      hub.description ? h("p", { class: "hint" }, hub.description) : null,
      hub.error ? h("p", { class: "fail-why" }, `Could not read it: ${hub.error}`) : null,
      hub.skills.length ? h("table", { class: "grid" }, h("tbody", {}, hub.skills.map((row) => h("tr", {},
        h("td", {}, h("b", {}, row.name), h("div", { class: "hint" }, row.description)),
        h("td", { class: "n" }, `v${row.version}`),
        h("td", {}, row.update ? h("span", { class: "badge warn" }, `update: you have v${row.installed}`) : row.installed ? h("span", { class: "badge" }, "installed")
          : row.same_name ? h("span", { class: "badge", title: "You have a skill with this name from somewhere else" }, "same name as yours") : null),
        h("td", {}, api.static ? null : h("button", { class: "linkish", onclick: async () => { state.preview = await api.hubFetch(hub.id, row.name); ctx.show(); } },
          row.update ? "Read the update" : row.installed ? "Read it" : "Read and install")))))) : null,
      p && p.hub === hub.id ? hubPreview(p, ctx) : null)),
    p?.error ? h("p", { class: "fail-why" }, p.error) : null,
    api.static ? null : h("div", { class: "two" },
      h("div", { class: "editor" }, h("h3", {}, "Add a hub"), where,
        h("div", { class: "row" }, h("button", { onclick: async () => {
          const r = await api.hubAdd(where.value);
          if (r.error) ctx.say(r.error); else { state.hub = null; ctx.show(); }
        } }, "Add"), h("button", { class: "linkish", onclick: () => { state.hub = null; ctx.show(); } }, "Check the hubs again"))),
      h("div", { class: "editor" }, h("h3", {}, "Publish one of yours"),
        h("p", { class: "hint" }, "Writes the skill into a hub folder (a clone of a shared repository, say) and lists it in its index.json, ready to commit. A skill with something that looks like a credential in it is refused."),
        yours.length ? [pick, folder, author, h("div", { class: "row" }, h("button", { onclick: async () => {
          state.published = await api.skillPublish(pick.value, folder.value, author.value); ctx.show();
        } }, "Publish"))] : h("p", { class: "hint" }, "You have no skills of your own yet."),
        state.published ? (state.published.error ? h("p", { class: "fail-why" }, state.published.error)
          : h("p", { class: "pass" }, `Wrote ${state.published.path} and listed it in ${state.published.index}.`)) : null))];
}

function hubPreview(p, ctx) {
  const update = p.current && p.current.version !== p.version;
  return h("div", { class: "preview" },
    h("p", {}, h("b", {}, p.name), ` v${p.version}`, p.author ? ` by ${p.author}` : "", `: ${p.description}`),
    h("p", { class: "hint" }, `Loads on: ${p.triggers.join(", ") || "(none)"} · ${fmt(p.bytes)} bytes from ${p.url}`),
    p.findings.length ? h("ul", { class: "checks" }, p.findings.map((f) => h("li", { class: "no" }, h("span", {}, f.label, h("small", {}, `  ${f.excerpt}`)))))
      : h("p", { class: "pass" }, "Nothing in it reads like an instruction to the agent or a credential."),
    p.current ? [h("p", { class: "hint" }, update ? `You have version ${p.current.version}; the hub has ${p.version}. Line by line:` : "You already have a skill with this name. Line by line:"),
      lineDiff(asText(p.current), asText(p))] : h("pre", { class: "data" }, p.body),
    h("div", { class: "row" },
      h("button", { class: "primary", onclick: async () => {
        const r = await api.skillInstall(p).catch((e) => ({ error: e.message }));
        state.preview = null; state.hub = null;
        ctx.say(r.error ? `Not installed: ${r.error}` : `Installed ${r.name}, version ${r.version}.${p.current ? " Your previous copy is kept in its history." : ""}`);
      } }, p.findings.length ? "Install anyway" : p.current ? "Install this version" : "Install"),
      h("button", { onclick: () => { state.preview = null; ctx.show(); } }, "Close")));
}

// ---------------------------------------------------------------- to and from other agents, by file or link
function transfer(ctx) {
  if (api.static) return null;
  const to = h("input", { value: "~/.claude/skills", "aria-label": "Folder to export to" });
  const url = h("input", { placeholder: "https://github.com/<someone>/<repo>/blob/main/<skill>/SKILL.md", "aria-label": "Address of a SKILL.md" });
  const f = state.fetched, ex = state.exported;
  return [h("h2", {}, "Other agents"), h("div", { class: "two" },
    h("div", { class: "editor" }, h("h3", {}, "Use these skills in Claude Code"),
      h("p", { class: "hint" }, "Writes each skill as <name>/SKILL.md in the format Claude Code reads (name and description in the front matter, the steps below). A file you changed there is left alone."),
      to, h("div", { class: "row" }, h("button", { class: "primary", onclick: async () => { state.exported = await api.skillExport(to.value).catch((e) => ({ error: e.message })); ctx.show(); } }, "Export"),
        h("span", { class: "hint" }, "on the computer running Loopwright")),
      ex ? (ex.error ? h("p", { class: "fail-why" }, ex.error) : h("ul", { class: "plain" }, ex.skills.map((x) => h("li", {}, h("code", {}, x.path), ` ${x.status}`)))) : null),
    h("div", { class: "editor" }, h("h3", {}, "Install a skill from a link"),
      h("p", { class: "hint" }, "A skill is text that sits in your agent's prompt whenever it matches, so it is fetched and shown to you first, with anything that reads like an instruction to the agent flagged. Nothing is saved until you press Install."),
      url, h("div", { class: "row" }, h("button", { onclick: async () => { state.fetched = await api.skillFetch(url.value); ctx.show(); } }, "Fetch and show me")),
      f ? (f.error ? h("p", { class: "fail-why" }, f.error) : h("div", { class: "preview" },
        h("p", {}, h("b", {}, f.name), `: ${f.description}`), h("p", { class: "hint" }, `Triggers: ${f.triggers.join(", ") || "(none)"} · ${fmt(f.bytes)} bytes from ${f.url}`),
        f.findings.length ? h("ul", { class: "checks" }, f.findings.map((x) => h("li", { class: "no" }, h("span", {}, `Reads like an instruction to the agent (${x.label})`, h("small", {}, `  ${x.excerpt}`))))) : h("p", { class: "pass" }, "Nothing in it reads like an instruction to the agent."),
        h("pre", { class: "data" }, f.body),
        h("div", { class: "row" }, h("button", { class: "primary", onclick: async () => {
          const r = await api.skillInstall(f).catch((e) => ({ error: e.message }));
          state.fetched = null; ctx.say(r.error ? `Not installed: ${r.error}` : `Installed the skill ${r.name}.`);
        } }, f.findings.length ? "Install anyway" : "Install"), h("button", { onclick: () => { state.fetched = null; ctx.show(); } }, "Discard")))) : null))];
}

// ================================================================ IMPORT
const ACTION = { ADD: ["Add", ""], UPDATE: ["Replace", ""], HOLD: ["Hold for your OK", "warn"], ALIAS: ["Another name", ""], NOOP: ["Already known", "skip"], DROP: ["Refuse", "bad"] };

export async function importTab(ctx) {
  if (!state.sources) state.sources = await api.importSources().catch(() => ({ sources: [], found: [] }));
  const { sources, found } = state.sources;
  const source = h("select", { "aria-label": "Where the memory comes from" },
    sources.map((s) => h("option", { value: s.id, selected: state.payload?.source === s.id || null }, s.label)));
  const files = h("input", { type: "file", multiple: true, accept: ".md,.markdown,.txt,.json", "aria-label": "Memory files" });
  const folder = h("input", { type: "file", webkitdirectory: true, "aria-label": "A folder of memory files" });
  const paste = h("textarea", { rows: 5, placeholder: "Or paste it here: ChatGPT's saved memories, one per line, or any notes about you" });
  const preview = async (payload) => {
    state.busy = true; state.done = null; ctx.show();
    const r = await api.importRun(payload, false);
    state.busy = false; state.payload = payload; state.report = r;
    await ctx.show();
    document.querySelector(".import-report, #memory-body .fail-why")?.scrollIntoView({ block: "start", behavior: "smooth" });
  };
  const fromPage = async () => {
    const chosen = [...files.files, ...folder.files].filter((f) => /\.(md|markdown|txt|json)$/i.test(f.name));
    const read = await Promise.all(chosen.map(async (f) => ({ name: f.webkitRelativePath || f.name, text: await f.text() })));
    if (!read.length && !paste.value.trim()) return ctx.say("Choose files or a folder, or paste some text, first.");
    const exported = read.length === 1 && /\.json$/i.test(read[0].name) && !paste.value.trim();      // Memory, Export's own file
    preview({ source: exported ? "loopwright" : source.value, files: read, text: paste.value });
  };
  return [
    h("p", { class: "note", style: "margin-bottom:12px" },
      "Bring in what another assistant remembers about you. Claude Code keeps CLAUDE.md and per-project memory notes; Codex keeps memory summaries; Hermes keeps MEMORY.md and USER.md; OpenClaw keeps USER.md, MEMORY.md and dated daily notes. ",
      "Every line goes through the same decision as Loopwright's own memory writes: filed under a subject, compared with what is known, held for your OK if the source marked it as a guess or it is private, refused if it is a card number or a password. ",
      "The preview runs those real decisions against a scratch copy of your memory, so what it shows is exactly what will happen. Nothing is written until you say so."),
    found.length ? [h("h2", {}, "Found on this computer"), h("div", { class: "subjects" }, found.map((f) => h("div", { class: "subject import-source" },
      h("b", {}, f.label), h("span", { class: "subject-sum" }, f.what),
      h("span", { class: "subject-meta", title: f.files.map((x) => x.path).join("\n") }, `${plural(f.files.length, "file")}: ${f.files.slice(0, 2).map((x) => x.path.split("/").slice(-2).join("/")).join(", ")}${f.files.length > 2 ? ", ..." : ""}`),
      api.static ? null : h("button", { onclick: () => preview({ source: f.source, detected: true }) }, "Preview the import"))))]
      : h("p", { class: "hint" }, api.static ? "The recorded demo cannot read your files. Install Loopwright to import; a recorded example is below."
        : "No other assistant's memory in the usual places on the computer running Loopwright (~/.claude, ~/.codex, ~/.hermes, ~/.openclaw). You can still choose files below."),
    api.static ? null : h("div", { class: "editor" }, h("h3", {}, "From files or text"),
      h("div", { class: "row" }, h("span", { class: "hint" }, "It comes from"), source),
      h("div", { class: "row" }, h("label", { class: "hint" }, "Files ", files), h("label", { class: "hint" }, "or a whole folder ", folder)),
      paste, h("div", { class: "row" }, h("button", { class: "primary", onclick: fromPage }, "Preview"), h("span", { class: "hint" }, "Markdown, text or a Loopwright .json export"))),
    state.busy ? h("p", { class: "hint" }, "Reading...") : null,
    report(ctx, api.static && !state.report ? null : state.report),
    api.static && !state.report ? h("button", { onclick: () => preview({ source: "hermes" }) }, "Show the recorded example") : null];
}

function report(ctx, r) {
  if (state.done) {
    const d = state.done;
    return h("div", { class: "editor done" }, h("h3", {}, "Imported"), h("p", {}, d.reply || "Done."),
      h("div", { class: "row" },
        d.turn_id && ctx.replayRun ? h("button", { class: "primary", onclick: () => ctx.replayRun(d.turn_id) }, "Replay the import step by step") : null,
        d.counts?.HOLD ? h("a", { class: "linkish", href: "#memory" }, `Review the ${plural(d.counts.HOLD, "held fact")}`) : null));
  }
  if (!r) return null;
  if (r.error) return h("p", { class: "fail-why" }, r.error);
  const c = r.counts || {};
  return h("div", { class: "editor import-report" },
    h("h3", {}, `${r.recorded ? "Recorded example: what" : "What"} importing ${plural(r.files, "file")} from ${r.label} would do`),
    h("div", { class: "tiles" },
      h("div", { class: "tile" }, h("b", {}, (c.ADD || 0) + (c.UPDATE || 0)), h("span", {}, "Facts to add or replace")),
      h("div", { class: `tile ${c.HOLD ? "bad" : ""}` }, h("b", {}, c.HOLD || 0), h("span", {}, "Held for your OK")),
      h("div", { class: "tile" }, h("b", {}, c.ALIAS || 0), h("span", {}, "Other names")),
      h("div", { class: "tile" }, h("b", {}, c.NOOP || 0), h("span", {}, "Already known")),
      h("div", { class: "tile" }, h("b", {}, c.DROP || 0), h("span", {}, "Refused")),
      r.episodes ? h("div", { class: "tile" }, h("b", {}, r.episodes), h("span", {}, "Dated notes (episodes)")) : null),
    r.rows?.length ? h("div", { class: "scroll-x" }, h("table", { class: "grid" },
      h("thead", {}, h("tr", {}, h("th", {}, "Decision"), h("th", {}, "Fact"), h("th", {}, "Filed under"), h("th", {}, "From"))),
      h("tbody", {}, r.rows.map((row) => h("tr", {},
        h("td", {}, h("span", { class: `badge ${ACTION[row.action]?.[1] || ""}` }, ACTION[row.action]?.[0] || row.action)),
        h("td", {}, row.text, h("div", { class: "hint" }, row.why || ""), row.sensitive ? h("span", { class: "badge warn" }, `sensitive: ${row.sensitive}`) : null),
        h("td", { class: "hint" }, row.subject_name || row.subject || ""),
        h("td", { class: "hint", title: row.from }, `${row.file}:${row.line}`)))))) : h("p", { class: "hint" }, r.merged ? `A Loopwright export: ${r.merged.facts} fact(s) and ${r.merged.subjects} subject(s) to merge, ${r.merged.skipped} already here.` : "Nothing to import."),
    Object.keys(r.skipped || {}).length ? h("p", { class: "hint" }, `Left out: ${Object.entries(r.skipped).map(([k, v]) => `${v} ${k}`).join(", ")}.`) : null,
    r.recorded || api.static ? null : h("div", { class: "row" },
      h("button", { class: "primary", onclick: async () => {
        const done = await api.importRun(state.payload, true);
        if (done.error) return ctx.say(`Could not import: ${done.error}`);
        state.report = null; state.done = done; ctx.show();
      } }, "Import these"),
      h("button", { onclick: () => { state.report = null; ctx.show(); } }, "Cancel")));
}

export function resetImport() { state.report = null; state.done = null; }
