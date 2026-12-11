// Two more ways to read the same run, next to the architecture map.
//
//   sequence   who handed what to whom, in order: one lane per part of the agent, one arrow
//              per step (from the box the data came from to the box it landed in). It is the
//              diagram people draw on a whiteboard in a system-design interview, and it can be
//              copied as Mermaid text to paste into a doc.
//   timeline   where the time went: one bar per step on a shared clock, with the slowest step
//              and the model call that used the most tokens marked, and the prompt size of
//              every model call drawn above it (it grows each round of the loop).
//
// Both follow the player: the current step is highlighted, later ones are dimmed, and a
// click on any row moves the player there.

import { h, put, fmt, pillarVar } from "./util.js";

export const LANES = [
  ["you", "You", "gateway", ["user", "human"]],
  ["gateway", "Gateway", "gateway", ["gateway", "scheduler", "reply"]],
  ["guard", "Guardrails", "safety", ["guard_in", "guard_tool", "guard_out"]],
  ["memory", "Memory", "memory", ["working", "procedural", "gate", "semantic", "episodic", "kb", "consolidate", "index", "profile"]],
  ["context", "Context", "harness", ["context", "planner"]],
  ["model", "Model", "loop", ["model", "critic"]],
  ["tools", "Tools", "harness", ["toolgate", "tools", "workflow"]],
  ["workers", "Workers", "loop", ["subagent"]],
  ["ops", "LLM-Ops", "ops", ["evals", "cost", "trace", "release", "checkpoint"]],
];
const LANE_OF = Object.fromEntries(LANES.flatMap(([id, , , stages]) => stages.map((s) => [s, id])));
export const laneOf = (stage) => LANE_OF[stage] || "ops";

// Mermaid reads ; and # specially, and <> as markup.
const clean = (text) => String(text).replace(/[;#]/g, ",").replace(/[<>]/g, "").replace(/\s+/g, " ").trim().slice(0, 90);

export function toMermaid(events, title = "") {
  const used = LANES.filter(([id]) => events.some((e) => laneOf(e.stage) === id || laneOf(e.src || e.stage) === id));
  const lines = ["sequenceDiagram"];
  if (title) lines.push(`  title ${clean(title)}`);
  for (const [id, label] of used) lines.push(`  participant ${id} as ${label}`);
  events.forEach((e, i) => {
    const from = laneOf(e.src || e.stage), to = laneOf(e.stage);
    const arrow = e.status === "blocked" || e.status === "error" ? "-x" : e.status === "skip" ? "-->>" : "->>";
    lines.push(`  ${from}${arrow}${to}: ${i + 1}. ${clean(e.title)}`);
    if (e.status === "warn" || e.status === "blocked") lines.push(`  Note over ${to}: ${e.status}`);
  });
  return lines.join("\n");
}

async function copy(text, button) {
  try { await navigator.clipboard.writeText(text); }
  catch {                                       // no clipboard permission (an http address on a phone): select it instead
    const area = h("textarea", { style: "position:fixed;opacity:0" }, text);
    document.body.append(area); area.select(); document.execCommand("copy"); area.remove();
  }
  const was = button.textContent;
  button.textContent = "Copied";
  setTimeout(() => { button.textContent = was; }, 1400);
}

export function createRunView(container, { onSeek }) {
  let mode = "sequence", last = null;

  function sequence(state) {
    const { events, index } = state;
    if (!events.length) return put(container, h("p", { class: "hint runview-empty" }, "Send a message or replay a run: each step appears here as an arrow between the parts of the agent."));
    const lanes = LANES.filter(([id]) => events.some((e) => laneOf(e.stage) === id || laneOf(e.src || e.stage) === id));
    const col = Object.fromEntries(lanes.map(([id], i) => [id, i]));
    const n = lanes.length, at = (i) => `${((i + 0.5) * 100) / n}%`;
    const rows = events.map((e, i) => {
      const a = col[laneOf(e.src || e.stage)], b = col[laneOf(e.stage)];
      const left = Math.min(a, b), span = Math.abs(a - b);
      const colour = pillarVar(LANES.find(([id]) => id === laneOf(e.stage))[2]);
      // a step on the right-hand lanes is labelled leftwards from its end, so the text is not cut off at the edge
      const leftward = left + span / 2 > (n - 1) / 2 + 0.5;
      const end = span ? `calc(100% - ${at(left + span)})` : `calc(100% - ${at(a)} + 10px)`;
      const label = h("span", { class: `seq-label ${leftward ? "leftward" : ""}`, style: leftward ? `left:4px;right:${end}` : `left:calc(${at(left)} + 6px)` },
        h("b", {}, i + 1), " ", e.title);
      const mark = span
        ? h("i", { class: `seq-arrow ${b > a ? "right" : "left"}`, style: `left:${at(left)};width:${(span * 100) / n}%` })
        : h("i", { class: "seq-self", style: `left:calc(${at(a)} - 5px)` });
      return h("div", { class: `seq-row ${e.status} ${e.span !== "main" ? "sub" : ""} ${i === index ? "now" : i > index ? "future" : ""}`,
        style: `--c:${colour}`, role: "button", tabindex: 0, title: e.detail || e.title,
        onclick: () => onSeek(i), onkeydown: (ev) => { if (ev.key === "Enter") onSeek(i); } }, mark, label);
    });
    const copyButton = h("button", { class: "ghost", onclick: () => copy(toMermaid(events, state.meta.title), copyButton) }, "Copy as Mermaid");
    put(container,
      h("div", { class: "runview-tools" }, h("span", { class: "hint" }, `${events.length} steps across ${n} parts. An arrow runs from where the data came from to where the step happened.`), copyButton),
      h("div", { class: "seq", style: `--n:${n}` },
        h("div", { class: "seq-head" }, lanes.map(([, label, pillar]) => h("span", { style: `--c:${pillarVar(pillar)}` }, label))),
        h("div", { class: "seq-body" },
          h("div", { class: "seq-lines", "aria-hidden": "true" }, lanes.map((_, i) => h("i", { style: `left:${at(i)}` }))),
          rows)));
    container.querySelector(".seq-row.now")?.scrollIntoView({ block: "nearest" });
  }

  function timeline(state) {
    const { events, index } = state;
    if (!events.length) return put(container, h("p", { class: "hint runview-empty" }, "Send a message or replay a run: each step appears here on a shared clock."));
    const end = Math.max(1, ...events.map((e) => e.t_ms || 0));
    const span = (e) => [Math.max(0, (e.t_ms || 0) - (e.dur_ms || 0)), e.t_ms || 0];
    const slowest = events.reduce((best, e, i) => ((e.dur_ms || 0) > (events[best]?.dur_ms || 0) ? i : best), -1);
    const calls = events.map((e, i) => [e, i]).filter(([e]) => e.kind === "model.call");
    const heaviest = calls.reduce((best, [e, i]) => ((e.data.tokens_in + e.data.tokens_out) > (best[0]?.data.tokens_in + best[0]?.data.tokens_out || -1) ? [e, i] : best), [null, -1])[1];
    const ms = (v) => (v >= 1000 ? `${(v / 1000).toFixed(2)} s` : `${v} ms`);
    const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => h("span", { style: `left:${f * 100}%` }, ms(Math.round(end * f))));
    const rows = events.map((e, i) => {
      const [a, b] = span(e);
      const colour = pillarVar(LANES.find(([id]) => id === laneOf(e.stage))[2]);
      const tags = [i === slowest && e.dur_ms ? h("em", { class: "tag" }, "slowest") : null,
                    i === heaviest ? h("em", { class: "tag" }, "most tokens") : null];
      const right = b / end > 0.8;          // a bar ending near the edge gets its time on its left
      return h("div", { class: `tl-row ${e.status} ${i === index ? "now" : i > index ? "future" : ""}`, style: `--c:${colour}`, role: "button", tabindex: 0,
        onclick: () => onSeek(i), onkeydown: (ev) => { if (ev.key === "Enter") onSeek(i); } },
        h("span", { class: "tl-name" }, h("b", {}, i + 1), tags, h("span", { class: "tl-title" }, e.title)),
        h("span", { class: "tl-track" }, h("i", { style: `left:${(a / end) * 100}%;width:max(3px, ${((b - a) / end) * 100}%)` }),
          e.dur_ms ? h("small", { style: right ? `right:${100 - (a / end) * 100}%;margin-right:6px` : `left:calc(${(b / end) * 100}% + 6px)` }, ms(e.dur_ms)) : null));
    });
    put(container,
      h("div", { class: "runview-tools" }, h("span", { class: "hint" }, `The whole turn took ${ms(end)}. Each bar is one step, placed on the turn's own clock; a step with no duration is a moment.`)),
      calls.length ? tokenGrowth(calls.map(([e]) => e), calls.findIndex(([, i]) => i === index), (k) => onSeek(calls[k][1])) : null,
      h("div", { class: "tl" }, h("div", { class: "tl-axis" }, h("span", { class: "tl-name" }), h("span", { class: "tl-track" }, ticks)), rows));
    container.querySelector(".tl-row.now")?.scrollIntoView({ block: "nearest" });
  }

  return {
    set mode(value) { mode = value; if (last) this.show(last); },
    get mode() { return mode; },
    show(state) { last = state; (mode === "timeline" ? timeline : sequence)(state); },
  };
}

// The prompt sent on each model call, as bars: in a loop every round re-sends everything before it plus
// the new tool result, so the bars climb. That growth is the cost of the loop, and why compaction exists.
export function tokenGrowth(calls, current = -1, onPick = null) {
  const top = Math.max(1, ...calls.map((c) => c.data.tokens_in || 0));
  return h("div", { class: "growth" },
    h("div", { class: "growth-head" }, h("b", {}, "Prompt size, model call by model call"),
      h("span", { class: "hint" }, calls.length > 1 ? `${fmt(calls[0].data.tokens_in)} to ${fmt(calls.at(-1).data.tokens_in)} tokens in` : `${fmt(calls[0].data.tokens_in)} tokens in`)),
    h("div", { class: "growth-bars" }, calls.map((c, k) => h("button", {
      class: `${k === current ? "now" : ""} ${c.span !== "main" ? "sub" : ""}`, type: "button",
      title: `${c.title}: ${fmt(c.data.tokens_in)} in, ${fmt(c.data.tokens_out)} out (${c.data.purpose})`,
      style: `height:${Math.max(6, (100 * (c.data.tokens_in || 0)) / top)}%`, onclick: onPick ? () => onPick(k) : null },
      h("span", {}, fmt(c.data.tokens_in))))),
    h("div", { class: "growth-foot hint" }, calls.map((c, k) => h("span", {}, c.data.purpose === "loop" && c.span === "main" ? `R${calls.slice(0, k + 1).filter((x) => x.data.purpose === "loop" && x.span === "main").length}` : c.data.purpose))));
}

// What changed in the prompt since the previous call of the same agent: the messages added (usually
// the tool result just returned), and any edit to the system prompt as a line diff.
export function promptDiff(event, events) {
  const before = events.slice(0, events.indexOf(event)).reverse()
    .find((e) => e.kind === "model.call" && e.span === event.span && e.data.prompt);
  const now = event.data.prompt;
  if (!now) return null;
  if (!before) return h("p", { class: "hint" }, "This is the first model call of this turn, so there is nothing earlier to compare it with.");
  const was = before.data.prompt;
  const seen = new Set(was.messages.map((m) => JSON.stringify(m)));
  const added = now.messages.filter((m) => !seen.has(JSON.stringify(m)));
  const grew = (event.data.tokens_in || 0) - (before.data.tokens_in || 0);
  const systemDiff = was.system === now.system ? null : lineDiff(was.system, now.system);
  const show = (m) => {
    const text = typeof m.content === "string" ? m.content : JSON.stringify(m.content ?? m, null, 1);
    return h("div", { class: "diff-msg" }, h("b", {}, m.role || "message"), h("pre", { class: "data" }, text.length > 1500 ? `${text.slice(0, 1500)}…` : text));
  };
  return h("div", { class: "diff" },
    h("p", {}, `Compared with ${before.title.replace(/\.$/, "")}: `, h("b", {}, `${grew >= 0 ? "+" : ""}${fmt(grew)} tokens in`),
      `, ${added.length} message${added.length === 1 ? "" : "s"} added`, systemDiff ? ", and the system prompt changed." : ". The system prompt is the same."),
    added.map(show),
    systemDiff ? [h("h3", {}, "System prompt, line by line"), systemDiff] : null);
}

// A plain longest-common-subsequence diff, enough for prompts of a few hundred lines.
export function lineDiff(a, b) {
  const x = a.split("\n").slice(0, 400), y = b.split("\n").slice(0, 400);
  const m = x.length, n = y.length;
  const L = Array.from({ length: m + 1 }, () => new Uint16Array(n + 1));
  for (let i = m - 1; i >= 0; i--) for (let j = n - 1; j >= 0; j--) L[i][j] = x[i] === y[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  const out = [];
  let i = 0, j = 0;
  while (i < m && j < n) {
    if (x[i] === y[j]) { out.push([" ", x[i]]); i++; j++; }
    else if (L[i + 1][j] >= L[i][j + 1]) out.push(["-", x[i++]]);
    else out.push(["+", y[j++]]);
  }
  while (i < m) out.push(["-", x[i++]]);
  while (j < n) out.push(["+", y[j++]]);
  // keep the changes and two lines of context around each
  const keep = new Set();
  out.forEach(([k], idx) => { if (k !== " ") for (let d = -2; d <= 2; d++) keep.add(idx + d); });
  const rows = [];
  out.forEach(([k, text], idx) => {
    if (!keep.has(idx)) { if (rows.at(-1) !== "gap") rows.push("gap"); return; }
    rows.push(h("div", { class: `dl ${k === "+" ? "add" : k === "-" ? "del" : ""}` }, `${k} ${text}`));
  });
  return h("div", { class: "linediff" }, rows.map((r) => (r === "gap" ? h("div", { class: "dl gap" }, "…") : r)));
}
