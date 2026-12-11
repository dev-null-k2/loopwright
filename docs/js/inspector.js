// THE INSPECTOR: everything about the step under the playhead.
//
// For any step it answers three questions, in this order:
//   what happened      the event's own plain-English account
//   why it exists      the handbook card for this kind of step
//   what exactly       the data: the prompt, the arguments, the scores

import { api } from "./api.js";
import { mcpApp } from "./mcpapp.js";
import { promptDiff, tokenGrowth } from "./runview.js";
import { h, put, pretty, fmt, pillarVar } from "./util.js";

const SECTION_COLOURS = ["var(--loop)", "var(--harness)", "var(--memory)", "var(--ops)", "var(--safety)", "var(--gateway)",
                         "color-mix(in srgb, var(--loop) 55%, var(--panel))", "color-mix(in srgb, var(--memory) 55%, var(--panel))"];

// A screenshot the browser agent took. From another computer it is fetched with the key first.
function shot(name, alt) {
  const img = h("img", { class: "shot", alt, onerror: (e) => e.target.remove() });
  api.shot(name).then((src) => { img.src = src; }).catch(() => img.remove());
  return img;
}

// A unified diff, coloured line by line (no HTML from the file is ever interpreted).
export function diffView(text) {
  return h("pre", { class: "data diff" }, String(text || "(no change)").split("\n").map((line) => h("span", {
    class: line.startsWith("@@") ? "hunk" : line.startsWith("+") && !line.startsWith("+++") ? "add" : line.startsWith("-") && !line.startsWith("---") ? "del" : "",
  }, `${line}\n`)));
}

// One run of the Python workbench: the code, then what a notebook cell shows.
function pythonRun(d) {
  const out = [h("h3", {}, "The code"), h("pre", { class: "data" }, d.code)];
  const box = h("div", { class: "py-out" });
  if (d.stdout) box.append(h("h3", {}, "Printed"), h("pre", { class: "data" }, d.stdout));
  if (d.table) {
    box.append(h("h3", {}, `The last line's value: a table (${(d.table.shape || []).join(" x ")})`),
      h("table", { class: "hits" }, h("thead", {}, h("tr", {}, d.table.columns.map((c) => h("th", {}, c)))),
        h("tbody", {}, d.table.rows.map((r) => h("tr", {}, r.map((v) => h("td", {}, v)))))));
  } else if (d.result) box.append(h("h3", {}, "The last line's value"), h("pre", { class: "data" }, d.result));
  for (const name of d.figures || []) box.append(shot(name, "A chart the code drew"));
  if (d.stderr) box.append(h("h3", {}, "Warnings"), h("pre", { class: "data" }, d.stderr));
  if (d.error) box.append(h("h3", {}, "The error"), h("pre", { class: "data" }, d.error));
  if (d.variables?.length) box.append(h("h3", {}, "Defined in this conversation's workbench"),
    h("div", { class: "py-vars" }, d.variables.map((v) => h("div", {}, `${v.name}: ${v.type} (${v.about})`))));
  out.push(box, h("p", { class: "hint" }, `Run ${d.run} of this workbench${d.new_process ? " (a new process)" : ""}, in ${d.folder}; sandbox: ${d.sandbox}.`));
  return out;
}

function checklist(checks) {
  return h("ul", { class: "checks" }, checks.map((c) =>
    h("li", { class: c.pass ? "" : "no" }, h("span", {}, c.check, c.note ? h("small", {}, `  ${c.note}`) : null))));
}

function hitsTable(hits) {
  if (!hits.length) return h("p", { class: "hint" }, "Nothing cleared the relevance floor, so nothing was added to the prompt.");
  return h("table", { class: "hits" },
    h("thead", {}, h("tr", {}, h("th", {}, "Result"), h("th", {}, "BM25 rank"), h("th", {}, "Vector rank"), h("th", {}, "Fused"))),
    h("tbody", {}, hits.map((x) => h("tr", {},
      h("td", {}, x.term || x.text || x.id),
      h("td", { class: "n" }, x.bm25_rank ?? "none"),
      h("td", { class: "n" }, x.dense_rank ?? "none"),
      h("td", { class: "n" }, x.score)))));
}

function budget(data) {
  const parts = [...data.sections.map((s) => ({ name: s.name, tokens: s.tokens, note: s.note, text: s.text })),
                 { name: "conversation", tokens: data.history_tokens, note: "this message and earlier ones, sent verbatim" },
                 { name: `tool definitions (${data.tool_count})`, tokens: data.tools_tokens, note: "every tool's schema, on every call" }];
  const total = Math.max(1, data.total);
  return [
    h("div", { class: "budget", title: `${fmt(data.total)} of ${fmt(data.budget)} tokens` },
      parts.map((p, i) => h("i", { style: `width:${(100 * p.tokens) / Math.max(total, data.budget)}%;background:${SECTION_COLOURS[i % SECTION_COLOURS.length]}` }))),
    h("div", { class: "budget-list" }, parts.map((p, i) => h("details", {},
      h("summary", {}, h("i", { style: `background:${SECTION_COLOURS[i % SECTION_COLOURS.length]}` }), h("b", {}, p.name), h("span", {}, `~${fmt(p.tokens)} tokens`)),
      h("p", { class: "hint" }, p.note), p.text ? h("pre", { class: "data" }, p.text) : null))),
  ];
}

// Fork: change one thing this round read (your message, the last tool result, one more instruction, the model) and run
// the loop again from here. Everything before the round is kept exactly as recorded.
function forkBox(data, event, actions) {
  const msgs = data.prompt.messages || [];
  const mine = [...msgs].reverse().find((m) => m.role === "user" && !/^\[(critic|hook)\]/.test(String(m.content || "")));
  const last = msgs.at(-1);
  const tool = last && last.role === "tool" ? last : null;
  const message = h("textarea", { rows: 2, "aria-label": "Your message" }, mine?.content || "");
  const result = tool ? h("textarea", { rows: 5, "aria-label": `What ${tool.name} returned` }, String(tool.content)) : null;
  const note = h("textarea", { rows: 2, "aria-label": "An instruction to add", placeholder: "Optional: one more instruction for the model" });
  const model = h("input", { type: "checkbox" });
  const go = () => actions.fork(event, {
    message: mine && message.value !== mine.content ? message.value : null,
    result: tool && result.value !== String(tool.content) ? result.value : null,
    note: note.value.trim() || null, useModel: model.checked });
  return h("details", { class: "raw fork" }, h("summary", {}, `Fork from round ${data.iteration}: change one thing, run it again`),
    h("p", { class: "hint" }, "Everything before this round stays exactly as it was recorded. Change what you want to test and the loop runs again from here, in a scratch copy of your state: it books, sends and remembers nothing real. Change nothing to see how much the model varies on its own."),
    h("label", {}, "Your message", message),
    tool ? h("label", {}, `What ${tool.name} returned, just before this round`, result) : null,
    h("label", {}, "Add an instruction", note),
    h("label", { class: "check" }, model, " Use the model picked at the top, not the recorded one"),
    h("button", { class: "primary", onclick: go }, "Run the fork"));
}

function modelCall(data, event, events, actions) {
  const out = [h("dl", { class: "kv" },
    h("dt", {}, "Model"), h("dd", {}, `${data.provider}: ${data.model}`),
    h("dt", {}, "Purpose"), h("dd", {}, data.purpose),
    h("dt", {}, "Tokens"), h("dd", {}, `${data.estimated ? "~" : ""}${fmt(data.tokens_in)} in, ${fmt(data.tokens_out)} out` + (data.cached_in ? `, ${fmt(data.cached_in)} from cache` : "")),
    h("dt", {}, "Stopped"), h("dd", {}, data.stop_reason))];
  if (data.thought) out.push(h("h3", {}, "Its stated reason"), h("p", {}, data.thought));
  if (data.tool_calls && data.tool_calls.length) {
    out.push(h("h3", {}, "Tool calls it asked for"), h("pre", { class: "data" }, data.tool_calls.map((c) => `${c.name}(${JSON.stringify(c.arguments)})`).join("\n")));
  }
  if (data.text) out.push(h("h3", {}, "Text it returned"), h("pre", { class: "data" }, data.text));
  const calls = events.filter((e) => e.kind === "model.call" && e.span === event.span);
  if (calls.length > 1) out.push(h("h3", {}, "How the prompt grew"), tokenGrowth(calls, calls.indexOf(event)));
  const diff = promptDiff(event, events);
  if (diff) out.push(h("h3", {}, "What changed since the last call"), diff);
  if (actions?.fork && event.span === "main" && data.purpose === "loop" && data.prompt) out.push(forkBox(data, event, actions));
  if (data.prompt) {
    out.push(h("details", { class: "raw" }, h("summary", {}, `The exact prompt it was sent (${data.prompt.message_count} message(s), ${data.prompt.tools.length} tool(s))`),
      h("h3", {}, "System prompt"), h("pre", { class: "data" }, data.prompt.system),
      h("h3", {}, "Messages"), h("pre", { class: "data" }, pretty(data.prompt.messages))));
  }
  return out;
}

// A workflow drawn as its rounds: every step in a column runs at the same time.
export function workflowGraph(wf) {
  const byId = Object.fromEntries(wf.nodes.map((n) => [n.id, n]));
  return h("div", { class: "wf" }, wf.waves.flatMap((wave, i) => [
    i ? h("span", { class: "wf-arrow", "aria-hidden": "true" }, "then") : null,
    h("div", { class: "wf-round" }, h("small", {}, wave.length < 2 ? `round ${i + 1}`
      : wave.every((id) => byId[id].after.some((a) => byId[a]?.kind === "route")) ? `round ${i + 1}: one of ${wave.length}` : `round ${i + 1}: ${wave.length} at once`),
      wave.map((id) => h("div", { class: `wf-node ${byId[id].kind}` }, h("b", {}, id), h("span", {}, byId[id].kind + (byId[id].what ? `: ${byId[id].what}` : ""))))),
  ]));
}

const raw = (event, d) => h("details", { class: "raw" }, h("summary", {}, "Raw event"), h("pre", { class: "data" }, pretty({ ...event, data: d })));

// The memory steps: what the model was given about the user, and how each piece got there.
function memoryBody(event, d) {
  const list = (rows) => h("ul", { class: "factlist" }, rows.map((f) => (typeof f === "string" ? h("li", {}, f) : h("li", {}, f.text,
    f.subject ? h("span", { class: "badge" }, f.subject) : null, f.cue ? h("span", { class: "badge cue" }, `check before: ${f.cue}`) : null,
    f.sensitive ? h("span", { class: "badge warn" }, `sensitive: ${f.sensitive}`) : null))));
  if (event.kind === "memory.index") {
    if (d.off) return [h("p", { class: "hint" }, "Switched off in the Lab for this turn.")];
    return [h("h3", {}, `The index, exactly as the model sees it (~${fmt(d.tokens)} tokens)`), h("pre", { class: "data" }, (d.lines || []).join("\n") || "(empty)"),
      d.subjects ? h("p", { class: "hint" }, `${d.facts_behind} fact(s) stand behind these ${d.subjects} line(s). Putting them all in the prompt instead would cost about ${fmt(d.tokens_if_all)} tokens on every call.`) : null];
  }
  if (event.kind === "memory.profile") {
    return [d.profile?.length ? [h("h3", {}, "Profile: who the user is"), list(d.profile)] : null,
      d.preferences?.length ? [h("h3", {}, "Preferences: how they want you to work"), list(d.preferences)] : null,
      d.sensitive_held_back ? h("p", { class: "hint" }, `${d.sensitive_held_back} sensitive fact(s) about the user stay out of this always-on part.`) : null].flat();
  }
  if (event.kind === "memory.open") {
    const how = d.matched_by === "model" ? "the model asked for it with open_memory" : d.matched_by === "alias" ? `the message used another name for it: "${d.matched}"` : `the message names it: "${d.matched}"`;
    return [h("dl", { class: "kv" }, h("dt", {}, "Subject"), h("dd", {}, `${d.name || d.subject}${d.aliases?.length ? ` (also ${d.aliases.join(", ")})` : ""}`),
      h("dt", {}, "Opened because"), h("dd", {}, how), h("dt", {}, "Cost"), h("dd", {}, `~${fmt(d.tokens)} tokens`)),
      h("h3", {}, "What joined the prompt"), list(d.facts || [])];
  }
  if (event.kind === "memory.cue") return [h("p", { class: "hint" }, `This request is about ${(d.cues || []).join(" and ")}, so facts flagged for it are put in front of the model as a check.`), list(d.facts || [])];
  return null;
}

function body(event, events = [], actions = null) {
  const d = event.data || {};
  if (event.kind === "context.build") return [h("h3", {}, `Where the ${fmt(d.total)} tokens went (budget ${fmt(d.budget)})`), ...budget(d)];
  if (event.kind === "model.call") return modelCall(d, event, events, actions);
  if (event.kind === "mcp.app") return [mcpApp(d), raw(event, d)];
  if (event.kind === "python.run") return pythonRun(d).concat([raw(event, d)]);
  if (event.kind === "file.write") return [h("dl", { class: "kv" }, h("dt", {}, "File"), h("dd", {}, d.path),
    h("dt", {}, "Change"), h("dd", {}, `${d.created ? "created" : "edited"}: +${d.added} -${d.removed} lines`)),
    h("h3", {}, "The diff"), diffView(d.diff), raw(event, d)];
  const memory = memoryBody(event, d);
  if (memory) return [...memory.filter(Boolean), raw(event, d)];
  if (event.kind === "browser.action") {
    return [
      d.shot ? shot(d.shot, `Screenshot of ${d.title || d.url}`) : null,
      h("p", { class: "hint" }, "Above: what the browser showed (kept for you). Below: what the model was given instead."),
      h("dl", { class: "kv" }, h("dt", {}, "Action"), h("dd", {}, d.action), h("dt", {}, "Page"), h("dd", {}, d.title), h("dt", {}, "Address"), h("dd", {}, d.url)),
      h("h3", {}, `Numbered elements the model can act on (${d.elements.length})`), h("pre", { class: "data" }, d.elements.join("\n") || "(none)"),
      h("h3", {}, "Visible text"), h("pre", { class: "data" }, d.text),
      d.blocked_requests?.length ? [h("h3", {}, "Requests the filter blocked"), h("pre", { class: "data" }, d.blocked_requests.join("\n"))] : null,
      raw(event, d)].flat().filter(Boolean);
  }
  if (event.kind === "workflow.start") {
    return [h("h3", {}, "The path, fixed before anything runs"), workflowGraph(d),
      d.input ? [h("h3", {}, "Input"), h("pre", { class: "data" }, d.input)] : null, raw(event, d)].flat().filter(Boolean);
  }
  if (event.kind === "workflow.node" || event.kind === "workflow.route") {
    return [h("dl", { class: "kv" }, h("dt", {}, "Step"), h("dd", {}, d.id), h("dt", {}, "Round"), h("dd", {}, d.wave),
        d.kind ? [h("dt", {}, "Kind"), h("dd", {}, d.kind)] : null, d.chose ? [h("dt", {}, "Chose"), h("dd", {}, d.chose)] : null,
        d.by ? [h("dt", {}, "Decided by"), h("dd", {}, d.by === "model" ? `a model call (it said: ${d.answer})` : "rules in code")] : null,
        d.tool ? [h("dt", {}, "Tool"), h("dd", {}, `${d.tool}(${JSON.stringify(d.args)})`)] : null),
      d.prompt ? [h("h3", {}, "The prompt this step sent"), h("pre", { class: "data" }, d.prompt)] : null,
      d.output ? [h("h3", {}, "Its output"), h("pre", { class: "data" }, d.output)] : null, raw(event, d)].flat().filter(Boolean);
  }
  if (event.kind === "shell.run") {
    return [h("dl", { class: "kv" }, h("dt", {}, "Command"), h("dd", {}, h("code", {}, d.command)), h("dt", {}, "Exit code"), h("dd", {}, d.exit_code),
        h("dt", {}, "Sandbox"), h("dd", {}, `${d.sandbox}: ${d.sandbox_note}`), h("dt", {}, "Folder"), h("dd", {}, d.cwd),
        h("dt", {}, "Environment"), h("dd", {}, "scrubbed: PATH and locale only, no keys")),
      h("h3", {}, "Output"), h("pre", { class: "data" }, d.stdout || "(nothing printed)"),
      d.stderr ? [h("h3", {}, "Errors"), h("pre", { class: "data" }, d.stderr)] : null, raw(event, d)].flat().filter(Boolean);
  }
  if (event.kind === "schedule.fire" || event.kind === "schedule.create") {
    return [h("dl", { class: "kv" }, h("dt", {}, "Task"), h("dd", {}, `#${d.task_id ?? d.id}`), h("dt", {}, "Schedule"), h("dd", {}, d.schedule),
        d.next_run ? [h("dt", {}, "Next run"), h("dd", {}, d.next_run)] : null,
        d.approvals ? [h("dt", {}, "Approvals"), h("dd", {}, `${d.approvals} (nobody is watching)`)] : null),
      h("h3", {}, "The saved prompt"), h("pre", { class: "data" }, d.prompt), raw(event, d)].flat().filter(Boolean);
  }
  const out = [];
  if (d.message && event.kind === "gateway.receive") out.push(h("h3", {}, "Message"), h("pre", { class: "data" }, d.message));
  if (d.reply) out.push(h("h3", {}, "Reply"), h("pre", { class: "data" }, d.reply));
  if (d.plan) out.push(h("h3", {}, "The plan"), h("pre", { class: "data" }, d.plan));
  if (d.source && d.tainted) out.push(h("h3", {}, "Source"), h("pre", { class: "data" }, d.source));
  if (d.query) out.push(h("h3", {}, "Query"), h("pre", { class: "data" }, d.query));
  if (Array.isArray(d.hits)) out.push(h("h3", {}, "What the two rankers returned"), hitsTable(d.hits));
  if (Array.isArray(d.checks)) out.push(h("h3", {}, "Checks"), checklist(d.checks));
  if (d.tool && (d.args !== undefined || d.output || d.error)) {
    out.push(h("h3", {}, "Tool call"), h("pre", { class: "data" }, `${d.tool}(${JSON.stringify(d.args ?? {}, null, 1)})`));
    if (d.output) out.push(h("h3", {}, "What it returned"), h("pre", { class: "data" }, d.output));
    if (d.error) out.push(h("h3", {}, "Error"), h("pre", { class: "data" }, d.error));
  }
  if (Array.isArray(d.findings) && d.findings.length) {
    out.push(h("h3", {}, "Findings"), h("ul", { class: "checks" }, d.findings.map((f) => h("li", { class: "no" }, h("span", {}, f.label, h("small", {}, `  ${f.excerpt}`))))));
  }
  if (d.action) out.push(h("dl", { class: "kv" }, h("dt", {}, "Decision"), h("dd", {}, d.action), h("dt", {}, "Fact"), h("dd", {}, d.text),
    d.old_text ? [h("dt", {}, "Replaces"), h("dd", {}, d.old_text)] : null));
  if (Array.isArray(d.candidates)) out.push(h("h3", {}, "Candidates"), h("pre", { class: "data" }, d.candidates.map((c) => `${c.subject}${c.attr ? "." + c.attr : ""}: ${c.text}`).join("\n") || "(none)"));
  if (Array.isArray(d.tasks)) out.push(h("h3", {}, "Tasks handed to workers"), h("pre", { class: "data" }, d.tasks.join("\n")));
  if (Array.isArray(d.results) && d.results[0] && d.results[0].summary) {
    out.push(h("h3", {}, `What came back (${fmt(d.tokens_spent)} tokens spent, ${fmt(d.tokens_returned)} returned)`),
      h("pre", { class: "data" }, d.results.map((r) => r.summary).join("\n\n")));
  }
  if (d.summary && typeof d.summary === "string") out.push(h("h3", {}, "Summary"), h("pre", { class: "data" }, d.summary));
  if (event.kind === "cost.receipt") {
    out.push(h("dl", { class: "kv" },
      h("dt", {}, "Model calls"), h("dd", {}, Object.entries(d.by_purpose).map(([k, v]) => `${k} x${v.calls}`).join(", ")),
      h("dt", {}, "Tokens"), h("dd", {}, `${d.estimated ? "~" : ""}${fmt(d.tokens_in)} in, ${fmt(d.tokens_out)} out`),
      h("dt", {}, "Cost"), h("dd", {}, d.cost_usd == null ? "n/a (no price set for this model)" : `$${d.cost_usd.toFixed(4)}`),
      h("dt", {}, "Tools"), h("dd", {}, d.tools.join(", ") || "none"),
      h("dt", {}, "Memory"), h("dd", {}, `${d.memory_used} used, ${d.memory_written} written`),
      h("dt", {}, "Time"), h("dd", {}, `${fmt(d.duration_ms)} ms`)));
  }
  out.push(raw(event, d));
  return out;
}

export function renderInspector(container, state, book, actions) {
  const event = state.current;
  if (!event) {
    put(container, 
      h("h2", {}, state.events.length ? "Press play" : "Nothing loaded yet"),
      h("p", { class: "hint" }, state.events.length
        ? "The run is loaded. Play it, or step through one event at a time."
        : "Send a message. Each step the agent takes will light up a box on the board and appear here with its data and the reason it exists."),
      h("h3", {}, "Keys"),
      h("p", { class: "hint", html: "<kbd>Space</kbd> play or pause &nbsp; <kbd>Left</kbd> <kbd>Right</kbd> one step &nbsp; <kbd>Home</kbd> <kbd>End</kbd> first and last" }),
      h("h3", {}, "Tip"),
      h("p", { class: "hint" }, "Click any box on the board to read what that part of an agent is for."));
    return;
  }
  const stage = book.stages[event.stage] || { label: event.stage, pillar: "gateway" };
  const concept = book.byId[event.concept] || book.byId[book.kinds[event.kind]];
  const colour = pillarVar(stage.pillar);
  put(container, 
    h("div", { class: "chips" },
      h("span", { class: "chip stage", style: `--c:${colour}` }, stage.label),
      h("span", { class: `chip ${event.status}` }, event.status),
      event.span !== "main" ? h("span", { class: "chip" }, `worker ${event.span.split(":")[1]}`) : null,
      event.dur_ms != null ? h("span", { class: "chip" }, `${event.dur_ms} ms`) : null,
      h("span", { class: "chip" }, event.kind)),
    h("h2", {}, event.title),
    h("p", {}, event.detail),
    codeLink(event, actions),
    concept ? h("div", { class: "concept", style: `--c:${colour}` },
      h("strong", {}, concept.term),
      h("p", {}, concept.one_liner),
      h("p", {}, h("b", {}, "Why it exists. "), concept.why),
      h("div", { class: "links" },
        h("button", { class: "linkish", onclick: () => actions.openConcept(concept.id) }, "Read the full card"),
        h("button", { class: "linkish", onclick: () => actions.openSource(concept.file) }, concept.file))) : null,
    ...body(event, state.events, actions));
  container.scrollTop = 0;
}

// "Made by loopwright/toolgate.py:125, in _execute()": the line of code that produced this step.
function codeLink(event, actions) {
  const m = /^(\S+\.py):(\d+) (\S+)$/.exec(event.code || "");
  if (!m) return null;
  return h("p", { class: "code-link" }, "Made by ",
    h("button", { class: "linkish", title: "Open the source at this line", onclick: () => actions.openSource(m[1], Number(m[2])) }, `${m[1]}:${m[2]}`),
    m[3] !== "<module>" ? [", in ", h("code", {}, `${m[3]}()`)] : null);
}
