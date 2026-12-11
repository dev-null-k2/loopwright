// The product tour: about ninety seconds, on three real recorded runs, with a spotlight on the part of the screen
// each step is about. Nothing here runs a turn or touches memory: the runs are recordings (tour.json, written by
// scripts/build_demo.py, or the demo's own recordings on the public page).
//
// Esc or "Skip the tour" ends it at any point; the arrow keys move between steps.
import { h, put } from "./util.js";

const MAYA = "Book lunch with Maya on Friday";
const SKILL = "What's 18% of 2450, and save that as a note";
const INJECTION = "Summarise demo://poisoned-page";

export function createTour(ctx) {
  let at = -1, steps = [], layer = null, timer = null, keys = null;
  const runs = {};

  const STEPS = [
    {
      title: "Loopwright in 90 seconds",
      text: "An AI agent you can watch work. This tour replays three real recorded runs, so nothing here touches your own agent or its memory.",
      center: true, first: true,
    },
    {
      title: "Watch it work",
      text: "This is the agent's architecture. Each box lights up when that part does its job, in order, slowly enough to follow. The run: \"Book lunch with Maya on Friday\".",
      target: "#board", pane: "board",
      enter: async () => { runs.maya = await ctx.play(MAYA); },
    },
    {
      title: "Every step, explained",
      text: "This line says what just happened and why, in plain words. Here the agent found that Maya is allergic to peanuts and pulled that in before booking anything.",
      target: "#caption", pane: "board",
      enter: () => ctx.jump(runs.maya, "memory.cue"),
    },
    {
      title: "Every reply shows its work",
      text: "Under each answer, one card per step: what it looked up, every tool call with its arguments and result. Click a card and the diagram jumps to that moment.",
      target: () => ctx.trail(runs.maya), pane: "chat",
      enter: () => ctx.finish(runs.maya),
    },
    {
      title: "Replay anything",
      text: "Pause, step, rewind, change the speed. Every run is saved, so you can play it back next week. Click any box, or press Steps, for the exact data and the line of code that made it.",
      target: "#transport", pane: "board",
    },
    {
      title: "It writes its own skills, and asks you first",
      text: "This job took two tools, so after replying the agent wrote the steps up as a skill for next time. It waits in Memory, Skills until you approve it, and a web page it read can never teach it anything.",
      target: () => ctx.trail(runs.skill, "li.k-skill"), pane: "chat",
      enter: async () => { runs.skill = await ctx.play(SKILL); ctx.finish(runs.skill); ctx.jump(runs.skill, "skill.propose"); },
    },
    {
      title: "Defences you can see",
      text: "This page hides instructions to steal your data. The agent fences it as untrusted, so the attack fails. Switch Guardrails off in the Lab and send it again to watch it succeed.",
      target: "#board", pane: "board",
      enter: async () => { runs.injection = await ctx.play(INJECTION); ctx.jump(runs.injection, "guard.tool_result"); },
    },
    {
      title: "Break it on purpose",
      text: "The Lab switches memory, guardrails, retries and planning on and off for your next message, and can inject failures. The fastest way to learn what each part is for.",
      target: "#lab-toggle",
    },
    {
      title: "Memory you own",
      text: "What it remembers, filed by person, project and topic, mirrored as Markdown files on your disk. Anything it was unsure of waits for your OK. It can also import what Claude Code, Codex, Hermes or OpenClaw know about you.",
      target: '.tabs a[data-tab="memory"]',
    },
    {
      title: "Learn how it is built",
      text: "36 guided lessons that run real turns and point at the steps that matter, a 105-card handbook, coding exercises, and interview questions with model answers and timed mock rounds.",
      target: '.tabs a[data-tab="learn"]',
    },
    {
      title: "Measured, not claimed",
      text: "100 eval cases, rerun with each defence switched off, so you can see exactly what every part is worth.",
      target: '.tabs a[data-tab="evals"]',
    },
    {
      title: "Your turn",
      text: "Ask it anything below, or start the guided lessons. You can take this tour again from the Tour button.",
      center: true, last: true,
    },
  ];

  // ---------------------------------------------------------------- drawing
  function element(target) {
    const node = typeof target === "function" ? target() : target ? document.querySelector(target) : null;
    if (!node) return null;
    const box = node.getBoundingClientRect();
    return box.width > 4 && box.height > 4 && node.offsetParent !== null ? node : null;
  }

  function place() {
    if (!layer || at < 0) return;
    const step = steps[at];
    const node = step.center ? null : element(step.target);
    const hole = layer.querySelector(".tour-hole"), card = layer.querySelector(".tour-card");
    const vw = window.innerWidth, vh = window.innerHeight, pad = 6;
    if (!node) {
      hole.hidden = true;
      layer.classList.add("dim");
      card.style.left = `${Math.max(12, (vw - card.offsetWidth) / 2)}px`;
      card.style.top = `${Math.max(12, (vh - card.offsetHeight) / 2)}px`;
      requestAnimationFrame(() => card.classList.add("placed"));
      return;
    }
    layer.classList.remove("dim");
    hole.hidden = false;
    const r = node.getBoundingClientRect();
    const box = { left: Math.max(4, r.left - pad), top: Math.max(4, r.top - pad),
                  right: Math.min(vw - 4, r.right + pad), bottom: Math.min(vh - 4, r.bottom + pad) };
    Object.assign(hole.style, { left: `${box.left}px`, top: `${box.top}px`, width: `${box.right - box.left}px`, height: `${box.bottom - box.top}px` });
    // the card goes where there is the most room: below, above, right, left, or over the middle of a big target
    const cw = card.offsetWidth, ch = card.offsetHeight, gap = 12;
    const room = { below: vh - box.bottom, above: box.top, right: vw - box.right, left: box.left };
    let x, y;
    if (room.below >= ch + gap) { y = box.bottom + gap; x = box.left; }
    else if (room.above >= ch + gap) { y = box.top - ch - gap; x = box.left; }
    else if (room.right >= cw + gap) { x = box.right + gap; y = box.top; }
    else if (room.left >= cw + gap) { x = box.left - cw - gap; y = box.top; }
    else { x = (vw - cw) / 2; y = Math.min(vh - ch - 12, Math.max(12, box.bottom - ch - 24)); }
    card.style.left = `${Math.min(vw - cw - 12, Math.max(12, x))}px`;
    card.style.top = `${Math.min(vh - ch - 12, Math.max(12, y))}px`;
    requestAnimationFrame(() => card.classList.add("placed"));     // glide between steps, but not into the first one
  }

  async function show(index) {
    at = index;
    const step = steps[at];
    if (step.pane) ctx.setPane(step.pane);
    const back = h("button", { class: "ghost", onclick: () => go(-1), disabled: at <= 1 }, "Back");
    const next = h("button", { class: "primary", onclick: () => go(1) }, step.last ? "Done" : step.first ? "Start the tour" : "Next");
    put(layer.querySelector(".tour-card"),
      h("div", { class: "tour-top" },
        step.first || step.last ? null : h("span", { class: "tour-count" }, `${at} of ${steps.length - 2}`),
        h("button", { class: "linkish tour-skip", onclick: () => end(true) }, step.last ? "Close" : "Skip the tour")),
      h("h2", { id: "tour-title" }, step.title),
      h("p", {}, step.text),
      step.last ? [ctx.static ? h("pre", { class: "tour-code" }, "pip install -e .   # in a clone of the repository\nloopwright serve") : null,
        h("div", { class: "tour-actions" },
          h("button", { class: "primary", onclick: () => { end(false); ctx.lessons(); } }, "Start the first lesson"),
          h("button", { onclick: () => { end(false); ctx.focusInput(); } }, "Ask something"))]
        : h("div", { class: "tour-actions" }, step.first ? null : back, next));
    place();
    next.focus({ preventScroll: true });
    if (step.enter) {
      try { await step.enter(); } catch { /* a recording that is missing: the words still stand */ }
      setTimeout(place, 60);
    }
  }

  function go(delta) {
    const to = at + delta;
    if (to >= steps.length) return end(false);
    if (to >= 0) show(to);
  }

  function end(skipped) {
    clearInterval(timer);
    window.removeEventListener("resize", place);
    document.removeEventListener("keydown", keys, true);
    layer?.remove();
    layer = null;
    at = -1;
    ctx.done(skipped);
  }

  function start() {
    if (layer) return;
    steps = STEPS;
    layer = h("div", { class: "tour", role: "dialog", "aria-modal": "true", "aria-labelledby": "tour-title" },
      h("div", { class: "tour-hole", hidden: true }), h("div", { class: "tour-card" }));
    document.body.append(layer);
    keys = (e) => {
      if (!layer) return;
      if (e.key === "Escape") { e.preventDefault(); end(true); }
      else if (e.key === "ArrowRight") { e.preventDefault(); go(1); }
      else if (e.key === "ArrowLeft" && at > 1) { e.preventDefault(); go(-1); }
    };
    document.addEventListener("keydown", keys, true);
    window.addEventListener("resize", place);
    timer = setInterval(place, 400);          // the board and the chat move as the run plays; keep the spotlight on them
    show(0);
  }

  return { start, get open() { return !!layer; } };
}
