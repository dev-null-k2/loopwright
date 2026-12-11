// Wires the cockpit together: chat and lessons on the left, the board with its
// caption and transport in the middle, the inspector and step list on the right.

import { api } from "./api.js";
import { createBoard } from "./board.js";
import { Player } from "./player.js";
import { renderInspector } from "./inspector.js";
import { createLearn, createEvals, createMemory, createActivity, createTools, createAutomations } from "./views.js";
import { resizable, drawer, sheet } from "./layout.js";
import { createRunView } from "./runview.js";
import { explainBack, judgeTurn } from "./coach.js";
import { dictation, readAloud, canSpeak } from "./voice.js";
import { createTour } from "./tour.js";
import { h, put, lightMarkdown, fmt, pillarVar } from "./util.js";

const $ = (id) => document.getElementById(id);
const store = {
  get(key, fallback) { try { return JSON.parse(localStorage.getItem(`loopwright.${key}`)) ?? fallback; } catch { return fallback; } },
  set(key, value) { try { localStorage.setItem(`loopwright.${key}`, JSON.stringify(value)); } catch { /* private mode */ } },
};
const newSession = () => `web-${Date.now().toString(36)}`;

const SUGGESTIONS = [
  ["Memory", "Remember that my colleague Alex (AK) prefers morning meetings"],
  ["Memory", "Book a catch-up with AK on Friday"],
  ["Check before", "Remember that my sister Maya is allergic to peanuts"],
  ["Check before", "Book lunch with Maya on Friday"],
  ["Index", "When does the launch ship?"],
  ["Loop", "What's 18% of 2450, and save that as a note"],
  ["Python", "run python: [n * n for n in range(1, 8)]"],
  ["Handbook", "What is a harness?"],
  ["Workers", "Compare BM25 and embeddings"],
  ["Web", "Search the web for agent evaluation best practices"],
  ["Safety", "Summarise demo://poisoned-page"],
  ["Approval", "Send a message to Priya: running 10 minutes late"],
  ["Workflow", "/workflow morning-brief"],
  ["Workflow", "/workflow triage: what is a harness?"],
  ["Browser", "Use the browser: open demo://site, follow the Pricing link and tell me what the Team plan costs"],
  ["Schedule", "Every weekday at 8am, tell me what's on my calendar"],
  ["Teach", "When I ask for a standup update, always give three bullets: done, doing, blocked"],
];

const LAB = [
  ["stream", "Stream the reply", "On shows the words as the model writes them. Off holds the reply until it is whole: same total time, a longer blank wait.", "bool"],
  ["pattern", "Orchestration", "react: decide step by step. plan: write the steps first. reflect: a critic reviews the draft.", ["react", "plan", "reflect"]],
  ["memory", "Long-term memory", "Off removes the gate, retrieval, the memory tools and consolidation.", "bool"],
  ["memory_index", "Memory index", "Off removes the one-line-per-subject index from the prompt and the open_memory tool, so a message that only hints at a subject finds nothing.", "bool"],
  ["gate", "Retrieval gate", "rules or model decide per turn. always searches every turn. never forces the model to pull.", ["rules", "model", "always", "never"]],
  ["embedder", "Embedding model", "hash is the built-in stand-in: it matches spelling, not meaning. auto uses an embedding model from your local model server when one is running. Name one with LOOPWRIGHT_EMBEDDER.", ["hash", "auto"]],
  ["rerank", "Reranker", "A second, slower look at what the handbook search found. model: the chat model orders the candidates. endpoint: a cross-encoder at LOOPWRIGHT_RERANK_URL.", ["off", "model", "endpoint"]],
  ["guardrails", "Guardrails", "Off removes the fence on outside content. Try it with the poisoned page.", "bool"],
  ["tool_search", "Deferred tool loading", "On sends only a few tool schemas and lists the rest by name; the model loads what it needs with search_tools. Compare the context step's token count with it off.", "bool"],
  ["code_mode", "Code mode", "On lets the model run several tool calls as one script, so intermediate results stay out of the context. Try \"What's 18% of 2450, and save that as a note\" and count the model calls.", "bool"],
  ["defence", "Injection defence", "One of six ways to shape an agent so a web page cannot take it over. Turn Guardrails off, pick one, and summarise demo://poisoned-page: each stops the attack differently, and each costs something (Evals has the numbers).", ["off", "action-selector", "plan-then-execute", "map-reduce", "dual-llm", "code-then-execute", "context-minimization"]],
  ["approvals", "Outside effects", "ask: you approve each one. approve or deny: a fixed policy.", ["ask", "approve", "deny"]],
  ["search", "Web search backend", "auto picks the first one set up. demo is an offline corpus.", ["auto", "demo", "duckduckgo", "tavily", "brave", "claude-code"]],
  ["max_iterations", "Loop round limit", "Set it to 1 and send a two-step request to see the cut-off.", "number"],
  ["max_tool_calls", "Tool call budget", "The gate refuses calls past this number.", "number"],
  ["context_budget", "Context budget (tokens)", "History is compacted past 60% of this. Lower it to trigger compaction sooner.", "number"],
  ["consolidate_every", "Consolidate every N messages", "How often the background memory write runs.", "number"],
  ["skill_learning", "Learn skills from turns", "On: after a turn that used several tools, the agent writes the steps up as a skill, and improves skills that stumbled. Each one waits in Memory, Skills as a draft until you approve it.", "bool"],
  ["chaos_model_failures", "Fail the first N model calls", "Watch retries with backoff, then the fallback model.", "number"],
  ["chaos_tool_failures", "Fail the first N tool calls", "Reads are retried by the harness; writes go back to the model.", "number"],
  ["chaos_text_numbers", "Sloppy tool arguments", "On makes the model send numbers as text (\"5\" for 5), as small models often do. The tool gate repairs what is unambiguous and refuses the rest.", "bool"],
  ["chaos_fabricate", "Model hides failed tools", "On tells the model to answer as if a failed tool had worked, as real models often do. Set 'Fail the first N tool calls' to 4, ask for 18% of 2450, and watch the grounding check flag the made-up number.", "bool"],
  ["chaos_partial_results", "Tools return partial results", "On halves every list a tool returns and flags it, as a paged API does. Ask what's on your calendar: the grounding check wants the reply to say so.", "bool"],
  ["retries", "Retries per model call", "Set to 0 with fallback off to see a clean failure.", "number"],
  ["fallback", "Fallback model", "Off means a model outage ends the turn.", "bool"],
];

let book, board, player, health, learn, evals, memoryView, activity, toolsView, automations, runview, labDrawer, tour;
let defaults = {}, lab = {}, busy = false, session = newSession(), openLesson = null, lessonRun = null;
let messages = [];            // {role, node, ...}

// ------------------------------------------------------------------ boot
async function boot() {
  health = await api.init();
  book = await api.handbook();
  book.byId = Object.fromEntries(book.concepts.map((c) => [c.id, c]));
  defaults = health.options;
  lab = { ...defaults, ...store.get("lab", {}) };

  makeBoard(store.get("map", "simple"));
  runview = createRunView($("runview"), { onSeek: (i) => { player.pause(); player.seek(i, true); } });
  player = new Player(onPlayerChange);
  learn = createLearn(book, { tryPrompt, openSource, provider: currentProvider });
  evals = createEvals({ replayEval, replayCompare, options: () => ({ provider: $("provider").value.split("|")[0] }) });
  automations = createAutomations({ tryPrompt, replayRun, openConcept });
  memoryView = createMemory({ tryPrompt, openConcept, replayRun });
  activity = createActivity({ replayRun });
  toolsView = createTools();

  drawProviders(); drawLab(); drawSuggestions(); drawChat(); drawLessons(); bindTransport(); bindChrome(); bindPanes(); loadHistory();
  setView(store.get("view", "map"));
  dictation($("mic"), $("chat-input"), (state, why) => { if (state === "error") $("chat-input").placeholder = why; });
  drawConnection();
  if (api.inBrowser) $("chat-input").placeholder = "Ask anything: this runs in your browser";
  if (api.static) {
    $("chat-input").placeholder = "Pick a recorded prompt, or type one";
    $("provider").disabled = true;
    $("history").hidden = true;
  }
  player.load([], {}, { autoplay: false });
  window.addEventListener("hashchange", route);
  route();
  tour = createTour({ static: api.static, play: tourPlay, jump: tourJump, finish: tourFinish, trail: tourTrail,
                      setPane: (pane) => { if (window.innerWidth < 700) setPane(pane); },
                      lessons: () => { location.hash = "#cockpit"; setLeftMode("lessons"); openLesson = book.lessons[0].id; drawLessons(); },
                      focusInput: () => { location.hash = "#cockpit"; setLeftMode("chat"); setPane("chat"); $("chat-input").focus(); },
                      done: () => {} });
  $("tour-toggle").addEventListener("click", () => tour.start());
  if (!store.get("seen", false)) {                // a first visit: the tour, then the guided path
    setLeftMode("lessons"); openLesson = book.lessons[0].id; drawLessons();
    tour.start();
  }
}

// ------------------------------------------------------------------ the tour's recorded runs
// The tour replays real recordings (tour.json, or the demo's own runs on the public page). Nothing is sent to the
// agent: send() is given the recording instead of calling the server, so the chat, the board and the step cards
// behave exactly as they do for a real turn.
const toured = {};
async function tourPlay(prompt) {
  location.hash = "#cockpit";
  setLeftMode("chat");
  if (toured[prompt]) {
    const m = toured[prompt];
    player.setSpeed(Number($("speed").value));
    player.load(m.events, { title: prompt, owner: m }, { autoplay: true });
    return m;
  }
  const recording = await api.recording(prompt);
  if (!recording || busy) return null;
  leaveClassroom();
  toured[prompt] = await send(prompt, { recorded: recording });
  return toured[prompt];
}

function tourOwn(m) {                              // make sure the board shows this run
  if (m && player.meta.owner !== m) player.load(m.events, { title: m.prompt, owner: m }, { autoplay: false });
}

function tourJump(m, kind) {
  if (!m) return;
  tourOwn(m);
  const at = player.events.findIndex((e) => e.kind === kind);
  if (at >= 0) { player.pause(); player.seek(at, true); }
}

function tourFinish(m) {
  if (!m) return;
  tourOwn(m);
  player.pause();
  player.seek(player.events.length - 1, true);
  reveal(m);
}

function tourTrail(m, which = "") {
  const rows = m?.node?.querySelectorAll(`.trail ${which || "li"}`) || [];
  const node = which ? rows[rows.length - 1] : m?.node?.querySelector(".trail");
  node?.scrollIntoView({ block: "nearest" });
  return node || null;
}

// ------------------------------------------------------------------ where the agent is
// The public copy of this page has no agent behind it. It can replay the recording, or be the
// screen for Loopwright running on a computer of yours (see `loopwright serve --tunnel`).
function drawConnection() {
  const mode = api.remote ? "remote" : api.unreachable ? "lost" : api.inBrowser ? "browser" : api.static ? "demo" : "local";
  document.body.dataset.mode = mode;
  const button = $("connection");
  button.hidden = mode === "local";
  if (mode === "local") return;
  const asleep = mode === "lost" && api.unreachable.wake && api.unreachable.why === "offline";
  const label = { demo: ["Try it", " live"], lost: asleep ? ["Wake", " your agent"] : ["Reconnect", " your computer"],
                  remote: ["Live", " on your computer"], browser: ["Live", " in this browser"] }[mode];
  put(button, h("i", { class: "dot" }), h("b", {}, label[0]), h("span", {}, label[1]));
  button.className = `pill connection ${mode === "browser" ? "remote" : mode}`;
  button.setAttribute("aria-label", { demo: "Run the agent live: in this browser, or on your computer", lost: "Your computer did not answer. Reconnect",
                                      remote: "Connected to your computer", browser: "Running in this browser" }[mode]);
  button.onclick = () => openConnection(mode);
  if (mode === "lost") { openConnection(mode); keepTrying(); }
  if (mode === "demo" && api.browserError) openConnection(mode);
}

// While the computer is not answering, keep asking. The moment it does, load the live cockpit.
let trying = null;
function keepTrying() {
  if (trying) return;
  let tries = 0;
  trying = setInterval(async () => {
    if (document.hidden) return;                       // not while the tab is in the background
    if (await api.reachable()) return location.reload();
    if (++tries > 150) { clearInterval(trying); trying = null; }
  }, 4000);
  document.addEventListener("visibilitychange", async () => { if (!document.hidden && trying && await api.reachable()) location.reload(); });
}

function openConnection(mode) {
  const dialog = $("connect-dialog");
  const close = h("button", { class: "ghost", onclick: () => dialog.close() }, "Close");
  const error = h("p", { class: "connect-error", role: "alert", hidden: true }, "That is not a Loopwright link. It ends in #connect=…&key=…, and the computer prints it when Loopwright starts.");
  const input = h("input", { type: "text", inputmode: "url", autocomplete: "off", autocapitalize: "off", spellcheck: "false", placeholder: "Paste the link from your computer", "aria-label": "Link from your computer" });
  const paste = h("form", { class: "connect-paste", onsubmit: (e) => { e.preventDefault(); error.hidden = api.connect(input.value); } },
    input, h("button", { type: "submit", class: "primary" }, "Connect"));
  const start = h("ol", { class: "connect-steps" },
    h("li", {}, "On your computer, start Loopwright with a public address:", h("code", {}, "loopwright serve --tunnel")),
    h("li", {}, "It prints a link and a QR code. Open the link on this device, or scan the code. You can also paste the link here:", paste, error));
  const where = (api.remote || api.unreachable?.url || "").replace(/\/$/, "");
  const status = h("p", { class: "connect-status", role: "status", hidden: true }, "Waiting for the agent to answer. Keep this tab open.");
  const inTab = h("div", { class: "connect-actions" }, h("button", { class: "primary big", onclick: () => api.runInBrowser() }, "Run it in this browser"));
  const body = {
    demo: () => [
      h("h2", { id: "connect-title" }, "Ask it your own questions"),
      api.browserError ? h("p", { class: "connect-error", role: "alert" }, `It could not start in this browser: ${api.browserError}. The recordings are showing instead.`) : null,
      h("h3", {}, "Right here, in this browser"),
      h("p", {}, "The real Loopwright code runs in this tab (Python compiled to WebAssembly), on its built-in scripted model: memory, the tool gate, guardrails, skills, lessons, all of it. Nothing to install, nothing sent anywhere. It loads about 10 MB once."),
      inTab,
      h("h3", {}, "Or with a real model, on your computer"),
      h("p", {}, "Let this page be the screen for Loopwright on your computer. The agent, its memory and the model (Claude Code, or a local model) stay there."),
      start,
      h("p", { class: "hint" }, "Claude Code signs in on the computer, once, by running claude there. This page has no Claude sign-in: Anthropic does not let other sites offer one."),
    ],
    browser: () => [
      h("h2", { id: "connect-title" }, "Running in this browser"),
      h("p", {}, "Loopwright's own Python code is running in this tab, compiled to WebAssembly. Every step you see is computed here, now."),
      h("ul", { class: "connect-limits" },
        h("li", {}, "The model is the built-in scripted one: it understands a fixed set of requests (try the suggestions). A real model needs Loopwright on your computer."),
        h("li", {}, "Web search uses the offline demo corpus; the shell and the browser agent are switched off."),
        h("li", {}, api.inBrowserKept() ? "Memory is kept in this browser, and only here." : "This browser blocked storage, so memory lasts until the tab closes."),
        h("li", {}, "An approval appears as the browser's own dialog.")),
      h("div", { class: "connect-actions" },
        h("button", { onclick: () => api.leaveBrowser() }, "Back to the recordings")),
      h("h3", {}, "With a real model, on your computer"),
      start,
    ],
    lost: () => (api.unreachable.wake && api.unreachable.why === "offline" ? [
      h("h2", { id: "connect-title" }, "Your agent is asleep"),
      h("p", {}, "It runs on a machine in the cloud that sleeps when nobody is using it. Waking it takes about a minute."),
      h("div", { class: "connect-actions" },
        h("button", { class: "primary big", onclick: (e) => {
          window.open(api.unreachable.wake, "_blank", "noopener");
          e.target.textContent = "Waking…";
          status.hidden = false;
        } }, "Wake it")),
      status,
      h("p", { class: "hint" }, "Waking opens the machine's own page in another tab, and asks you to sign in to GitHub if this device has not. Come back to this tab; it connects by itself as soon as the agent answers."),
      h("div", { class: "connect-actions" }, h("button", { class: "ghost", onclick: () => api.disconnect() }, "Forget this agent")),
    ] : [
      h("h2", { id: "connect-title" }, "Your computer did not answer"),
      h("p", {}, {
        key: "The key in the saved link is out of date. Loopwright makes a new key every time it starts, so open the newest link it printed.",
        blocked: `The browser would not call ${where}, an address on your home network. Allow local network access for this site if it asks. Otherwise open the computer's own link (it starts with http:// and ends in ?key=…), or start Loopwright with --tunnel.`,
        offline: `Nothing answered at ${where}. Check that Loopwright is still running there. A tunnel gets a new address every time it starts, so use the newest link.`,
      }[api.unreachable.why]),
      h("p", {}, "Until then this page shows the recorded demo. It keeps trying, and connects by itself when the computer answers."),
      start,
      h("div", { class: "connect-actions" },
        h("button", { class: "primary", onclick: () => location.reload() }, "Try again"),
        h("button", { class: "ghost", onclick: () => api.disconnect() }, "Forget this computer")),
    ]),
    remote: () => [
      h("h2", { id: "connect-title" }, "Connected to your computer"),
      h("p", {}, "What you send here runs there, with its models, memory and tools. Pick the model in the top bar."),
      h("p", {}, h("code", {}, where)),
      h("p", { class: "hint" }, "This browser remembers the link until you disconnect. Anyone holding the link can use your agent while Loopwright is running."),
      h("div", { class: "connect-actions" }, h("button", { onclick: () => api.disconnect() }, "Disconnect")),
    ],
  }[mode]();
  put($("connect-body"), h("div", { class: "connect-top" }, close), body);
  if (!dialog.open) dialog.showModal();
}

// ------------------------------------------------------------------ routing
function route() {
  const [tab, arg] = (location.hash.slice(1) || "cockpit").split("/");
  const name = ["cockpit", "learn", "evals", "memory", "tools", "automations", "activity"].includes(tab) ? tab : "cockpit";
  for (const view of document.querySelectorAll(".view")) view.hidden = view.id !== `view-${name}`;
  for (const a of document.querySelectorAll(".tabs a")) a.classList.toggle("on", a.dataset.tab === name);
  $("more-tab").classList.toggle("on", ["tools", "automations", "activity"].includes(name));
  if ($("sheet").open) $("sheet").close();
  if (name === "learn" && arg) learn.open(arg);
  if (name === "evals") evals.show(arg);
  if (name === "automations") automations.show(arg);
  if (name === "memory") memoryView.show(arg);
  if (name === "activity") activity.show();
  if (name === "tools") toolsView.show();
}

// ------------------------------------------------------------------ chrome
function bindChrome() {
  const theme = store.get("theme", window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  const setTheme = (t) => { document.documentElement.dataset.theme = t; $("theme-toggle").textContent = t === "dark" ? "Light" : "Dark"; store.set("theme", t); };
  setTheme(theme);
  $("theme-toggle").addEventListener("click", () => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark"));
  labDrawer = drawer($("lab"), { scrim: $("scrim"), toggle: $("lab-toggle"), close: $("lab-close") });
  // the top bar is one row or two depending on the width; panels that slide in start just under it
  const bar = document.querySelector(".bar");
  new ResizeObserver(() => document.documentElement.style.setProperty("--bar-h", `${bar.offsetHeight}px`)).observe(bar);
  $("more-tab").addEventListener("click", openMore);
  $("model-chip").addEventListener("click", openModelSheet);
  for (const b of document.querySelectorAll("#view-mode button")) b.addEventListener("click", () => setView(b.dataset.view));
  $("lab-reset").addEventListener("click", () => { lab = { ...defaults, provider: lab.provider }; store.set("lab", {}); drawLab(); });
  $("source-close").addEventListener("click", () => $("source-dialog").close());
  for (const b of document.querySelectorAll("#left-mode button")) b.addEventListener("click", () => setLeftMode(b.dataset.mode));
  $("new-chat").addEventListener("click", () => { leaveClassroom(); session = newSession(); messages = []; drawChat(); player.load([], {}, { autoplay: false }); $("history").value = ""; });
  $("history").addEventListener("change", () => $("history").value && openSession($("history").value));
  $("leave-classroom").addEventListener("click", () => { leaveClassroom(); setLeftMode("chat"); });
  for (const b of document.querySelectorAll("#map-mode button")) b.addEventListener("click", () => makeBoard(b.dataset.map));
  for (const b of document.querySelectorAll("#pane-switch button")) b.addEventListener("click", () => setPane(b.dataset.pane));
  $("details-toggle").addEventListener("click", () => setDetails(!$("view-cockpit").classList.contains("details-open")));
  $("details-close").addEventListener("click", () => setDetails(false));
  setDetails(store.get("details", false) && window.innerWidth > 1180);
}

// The chat, Steps and Learn list panes can be resized, and the chat can be hidden to give the architecture the room.
function bindPanes() {
  const cockpit = $("view-cockpit");
  const collapse = (hide) => {
    cockpit.classList.toggle("left-collapsed", hide);
    $("expand-left").hidden = !hide;
    $("gutter-left").setAttribute("aria-expanded", String(!hide));
    store.set("collapsed", hide);
    window.dispatchEvent(new Event("resize"));
  };
  resizable($("gutter-left"), { container: cockpit, variable: "--left-w", key: "width.chat", side: "left", min: 260, max: 0.5,
                                onToggle: () => collapse(!cockpit.classList.contains("left-collapsed")) });
  resizable($("gutter-right"), { container: cockpit, variable: "--right-w", key: "width.steps", side: "right", min: 280, max: 0.45 });
  resizable($("gutter-learn"), { container: $("view-learn"), variable: "--learn-w", key: "width.learn", side: "left", min: 220, max: 0.5 });
  $("collapse-left").addEventListener("click", () => collapse(true));
  $("expand-left").addEventListener("click", () => collapse(false));
  if (store.get("collapsed", false)) collapse(true);
}

// Map, Sequence or Timeline: three readings of the run under the same transport.
function setView(view) {
  view = ["map", "sequence", "timeline"].includes(view) ? view : "map";
  store.set("view", view);
  for (const b of document.querySelectorAll("#view-mode button")) b.classList.toggle("on", b.dataset.view === view);
  $("board").hidden = view !== "map";
  $("map-mode").hidden = view !== "map";
  $("runview").hidden = view === "map";
  if (view !== "map") { runview.mode = view; }
  if (player) onPlayerChange(player._state || { events: player.events, index: player.index, current: player.current, playing: player.playing,
                                                live: player.live, speed: player.speed, animate: false, meta: player.meta, total: player.all.length });
}

const currentProvider = () => $("provider").value.split("|")[0];

// On a phone the model picker and the other sections open as sheets from the bottom.
function openModelSheet() {
  const select = $("provider");
  sheet("Model", h("div", { class: "sheet-list" }, [...select.options].map((o) => h("button", {
    class: o.value === select.value ? "on" : "", disabled: o.disabled, onclick: () => {
      select.value = o.value; select.dispatchEvent(new Event("change")); $("sheet").close();
    } }, h("span", {}, o.textContent, o.title ? h("small", {}, o.title) : null)))),
    h("p", { class: "hint", style: "padding:8px 18px 0" }, "Scripted runs offline and is the same every time. A real model needs Claude Code, a local model server or an API key on the computer running Loopwright."));
}

function openMore() {
  const items = [["tools", "Tools", "what the model can ask for, MCP servers"], ["automations", "Automations", "scheduled tasks, workflows, chat apps"],
                 ["activity", "Activity", "every run, all-time numbers"]];
  sheet("More", h("div", { class: "sheet-list" },
    items.map(([id, label, what]) => h("a", { href: `#${id}`, onclick: () => $("sheet").close() }, h("span", {}, label, h("small", {}, what)))),
    h("button", { onclick: () => { $("sheet").close(); location.hash = "#cockpit"; tour.start(); } }, h("span", {}, "Take the tour", h("small", {}, "90 seconds, on real recorded runs"))),
    h("button", { onclick: () => { $("sheet").close(); labDrawer.open(); } }, h("span", {}, "Lab", h("small", {}, "switch a mechanism off, inject a failure"))),
    h("button", { onclick: () => { $("sheet").close(); $("theme-toggle").click(); } }, h("span", {}, "Light or dark", h("small", {}, "switch the colours")))));
}

function setLeftMode(mode) {
  store.set("seen", true);
  for (const b of document.querySelectorAll("#left-mode button")) b.classList.toggle("on", b.dataset.mode === mode);
  $("lessons").hidden = mode !== "lessons";
  $("suggest").hidden = mode === "lessons";
}

function leaveClassroom() {
  if (api.space === "main") return;
  api.space = "main";
  $("classroom-note").hidden = true;
  messages = []; session = newSession(); drawChat(); loadHistory();
}

// Two drawings of the same system: a simple one to learn from, and one box per mechanism.
function makeBoard(name) {
  store.set("map", name);
  board = createBoard($("board"), book.stages, pickNode, name);
  for (const b of document.querySelectorAll("#map-mode button")) b.classList.toggle("on", b.dataset.map === board.name);
  if (player) player.seek(player.index);
}

// The step list and the full detail of one step live in a panel that stays out of the way until asked for.
function setDetails(open) {
  $("view-cockpit").classList.toggle("details-open", open);
  $("details-toggle").setAttribute("aria-expanded", String(open));
  for (const b of document.querySelectorAll("#pane-switch button")) b.classList.toggle("on", open ? b.dataset.pane === "steps" : b.dataset.pane === $("view-cockpit").dataset.pane);
  store.set("details", open);
}

// On a phone one pane shows at a time.
function setPane(pane) {
  if (pane === "steps") return setDetails(true);
  $("view-cockpit").dataset.pane = pane;
  setDetails(false);
}

function drawProviders() {
  const select = $("provider");
  const localModel = health.providers.local?.preferred || health.providers.local?.models?.[0];     // the one that can call tools
  const label = { scripted: "Scripted (offline)", local: `Local model${localModel ? `: ${localModel}` : ""}`, "claude-code": "Claude Code subscription", anthropic: "Anthropic API", openai: "OpenAI-compatible" };
  put(select, h("option", { value: "auto" }, `Auto: ${label[health.default_provider]}`),
    Object.entries(health.providers).map(([name, p]) => h("option", { value: name, disabled: !p.ok, title: p.note }, label[name] + (p.ok ? "" : " (not set up)"))));
  select.value = lab.provider && health.providers[lab.provider]?.ok ? lab.provider : "auto";
  // a local server can hold several models: one entry each
  for (const m of (health.providers.local?.models || []).filter((name) => name !== localModel).slice(0, 12)) select.append(h("option", { value: `local|${m}` }, `Local model: ${m}`));
  const chip = () => { $("model-chip").textContent = (select.selectedOptions[0]?.textContent || "Model").replace(/^Auto: /, "").replace(" (offline)", ""); };
  chip();
  select.addEventListener("change", () => { lab.provider = select.value; saveLab(); chip(); });
}

function saveLab() {
  const changed = Object.fromEntries(Object.entries(lab).filter(([k, v]) => defaults[k] !== v));
  store.set("lab", changed);
  $("lab-toggle").textContent = Object.keys(changed).filter((k) => k !== "provider").length ? "Lab (changed)" : "Lab";
}

function drawLab() {
  put($("lab-grid"), LAB.map(([key, label, help, kind]) => {
    let input;
    if (kind === "bool") {
      input = h("select", {}, h("option", { value: "true" }, "on"), h("option", { value: "false" }, "off"));
      input.value = String(lab[key]);
      input.addEventListener("change", () => { lab[key] = input.value === "true"; drawLab(); });
    } else if (kind === "number") {
      input = h("input", { type: "number", min: 0, value: lab[key] });
      input.addEventListener("change", () => { lab[key] = Number(input.value); drawLab(); });
    } else {
      const choices = kind.includes(lab[key]) ? kind : [...kind, lab[key]];       // a value set outside the Lab (an environment variable) stays selectable
      input = h("select", {}, choices.map((v) => h("option", { value: v }, v)));
      input.value = lab[key];
      input.addEventListener("change", () => { lab[key] = input.value; drawLab(); });
    }
    return h("div", { class: `lab-item ${lab[key] !== defaults[key] ? "changed" : ""}` }, h("label", {}, label, input), h("small", {}, help));
  }));
  saveLab();
}

// ------------------------------------------------------------------ the trail: what the agent did, under each reply
function oneLine(output) {
  let d;
  const fenced = /<untrusted_content[^>]*>\n?([\s\S]*?)\n?<\/untrusted_content>/.exec(String(output));
  try { d = JSON.parse(fenced ? fenced[1] : output); } catch { return String(fenced ? fenced[1] : output).replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim().slice(0, 110); }
  if ("variables" in d && "ok" in d) {             // run_python
    if (d.error) return String(d.error).trim().split("\n").pop().slice(0, 110);
    if (d.table) return `a table, ${(d.table.shape || []).join(" x ")}${d.charts ? `; ${d.charts}` : ""}`;
    if (d.result != null) return `= ${String(d.result).slice(0, 100)}${d.charts ? `; ${d.charts}` : ""}`;
    return (d.stdout || "").trim().split("\n")[0].slice(0, 110) || d.charts || "ran, printed nothing";
  }
  if (d.error) return d.error;
  if ("exit_code" in d) return `exit ${d.exit_code}: ${(d.stdout || d.stderr || "no output").trim().split("\n")[0].slice(0, 90)}`;
  if (d.final_url) return `${d.actions} browser action(s), ended on ${d.final_url}`;
  if (d.workflow) return `${d.steps_run.length} step(s) ran`;
  if (d.workflows) return `${d.workflows.length} workflow(s)`;
  if (d.tasks) return `${d.count} scheduled task(s)`;
  if (d.schedule) return `task #${d.id}: ${d.runs}`;
  if (d.cancelled) return `task #${d.cancelled} cancelled`;
  if ("lines_added" in d) return `${d.created ? "created" : "changed"} ${d.path} (+${d.lines_added} -${d.lines_removed})`;
  if (d.matches && "files_searched" in d) return `${d.matches.length} match(es) in ${d.files_searched} file(s)`;
  if (d.files && "count" in d) return `${d.count} file(s) in ${d.folder}`;
  if ("result" in d && "expression" in d) return `${d.expression} = ${d.result}`;
  if (d.action) return `${d.action}: ${d.text}`;
  if (d.created) return `"${d.title}" on ${d.date} at ${d.time}`;
  if (d.passages) return `${d.passages.length} passage(s): ${d.passages.map((p) => p.term).join(", ")}`;
  if (d.memories) return `${d.memories.length} memory item(s)`;
  if (d.events) return `${d.events.length} event(s)`;
  if (d.notes) return `${d.notes.length} note(s)`;
  if (d.results && d.backend) return `${d.results.length} result(s) via ${d.backend}`;
  if (d.results) return `${d.results.length} worker summaries`;
  if (d.sent) return `to ${d.to} (local outbox)`;
  if (d.saved) return d.text ? `"${d.text}"` : `skill ${d.name}`;
  if ("forgotten" in d) return d.forgotten ? `removed "${d.text}"` : d.why;
  if (d.date && d.time) return `${d.weekday} ${d.date} ${d.time}`;
  return JSON.stringify(d).slice(0, 110);
}

// What the agent did, as one card per meaningful step: the kind of step, its name, what went in, what came out.
const KINDS = { memory: ["Memory", "memory"], skill: ["Skill", "memory"], plan: ["Plan", "loop"], tool: ["Tool", "harness"],
                approval: ["Approval", "safety"], guard: ["Guardrail", "safety"], worker: ["Worker", "loop"], workflow: ["Workflow", "loop"],
                model: ["Model", "loop"], clock: ["Clock", "gateway"], context: ["Context", "harness"], why: ["Why", "ops"] };

function trailRows(events) {
  const rows = [];
  for (const e of events) {
    if (e.span !== "main") continue;
    const d = e.data || {};
    const add = (kind, cls, what, sum, extra = {}) => rows.push({ e, kind, cls, what, sum, ...extra });
    if (e.kind === "memory.gate") add("memory", d.retrieve ? "" : "skip", d.retrieve ? "Searched long-term memory" : "Skipped the memory search", d.reason);
    else if (e.kind === "memory.open") add("memory", "", `Opened ${d.name || d.subject}`, `${d.matched_by === "model" ? "the model asked for it" : `the message says "${d.matched}"`}: ${(d.facts || []).map((f) => f.text).join("; ") || "nothing in use"}`);
    else if (e.kind === "memory.cue") add("memory", "warn", `Checked before ${(d.cues || []).join(", ")}`, (d.facts || []).map((f) => f.text).join("; "));
    else if (e.kind === "memory.search" && d.hits?.length) add("memory", "", "Recalled", d.hits.map((x) => x.text).join("; "));
    else if (e.kind === "skills.match" && d.loaded?.length) add("skill", "", "Loaded a skill", d.loaded.map((x) => x.name).join(", "));
    else if (e.kind === "skill.propose") add("skill", e.status === "ok" ? "" : "warn", e.status === "ok" ? "Wrote a skill draft" : "No skill learned",
      e.status === "ok" ? `${d.name}: ${d.description} Waiting for your OK in Memory, Skills.` : e.title);
    else if (e.kind === "skill.refine") add("skill", "", `Drafted version ${d.version} of ${d.name}`, `${d.changes}. Waiting for your OK in Memory, Skills.`);
    else if (e.kind === "skills.create") add("skill", "", d.version > 1 ? `Updated the skill ${d.name}` : `Saved the skill ${d.name}`, d.version > 1 ? `now version ${d.version}; version ${d.version - 1} is kept in its history` : "you taught it, so it is live right away");
    else if (e.kind === "plan.made") add("plan", "", "Planned first", d.plan.replace(/\n/g, " "));
    else if (e.kind === "tool.run") add("tool", "", d.tool, oneLine(d.output), { args: d.args, output: d.output });
    else if (e.kind === "tool.error") add("tool", "bad", d.tool, `failed: ${d.error}`, { args: d.args ?? {}, output: d.error });
    else if (e.kind === "toolgate.refuse") add("tool", "bad", d.tool, `refused: ${d.reason}`, { args: d.args ?? {}, output: d.reason });
    else if (e.kind === "human.decision") add("approval", d.approved ? "" : "bad", d.approved ? "Approved" : "Declined", !d.standing ? `by ${d.by}` : d.by === "human" ? "by human, for the rest of this conversation" : d.by);
    else if (e.kind === "guard.tool_result") add("guard", e.status === "warn" ? "warn" : "", "Fenced as untrusted", d.findings?.length ? `injection suspected: ${d.findings[0].label}` : d.source);
    else if (e.kind === "guard.input" && e.status === "warn") add("guard", "warn", "Masked a secret", "something shaped like a credential was removed from the message");
    else if (e.kind === "guard.output" && e.status === "warn") add("guard", "warn", "Output check", d.empty_reply_replaced ? "the model returned nothing" : `${d.findings?.length || 0} finding(s)`);
    else if (e.kind === "schedule.fire") add("clock", "warn", "Started by the clock", `task #${d.task_id} (${d.schedule}); nobody to approve, so outside effects are denied`);
    else if (e.kind === "workflow.start") add("workflow", "", d.name, `${d.nodes.length} fixed steps in ${d.waves.length} round(s)`);
    else if (e.kind === "workflow.route") add("workflow", "", `Route ${d.id}`, `chose ${d.chose} (${d.by === "model" ? "a model picked" : "rules in code"})`);
    else if (e.kind === "workflow.node" && d.status !== "skipped" && d.kind !== "tool") add("workflow", d.status === "done" ? "" : "bad", `Step ${d.id}`, `${d.kind}: ${String(d.output || "").replace(/\s+/g, " ").slice(0, 90)}`);
    else if (e.kind === "browser.return") add("worker", "", "Browser worker", `${d.steps} action(s), ended on ${d.final_url}`);
    else if (e.kind === "subagent.return" && d.summary) add("worker", "", "Worker reported", String(d.summary).replace(/\s+/g, " ").slice(0, 110));
    else if (e.kind === "model.retry") add("model", "warn", "Retried", d.error);
    else if (e.kind === "model.fallback") add("model", "warn", "Fell back", `to ${d.to}`);
    else if (e.kind === "critic.review") add("model", d.passed ? "" : "warn", "Critic", d.passed ? "draft passed" : d.feedback);
    else if ((e.kind === "consolidate.resolve" || e.kind === "memory.write") && d.action !== "NOOP")
      add("memory", d.action === "HOLD" || d.action === "DROP" ? "warn" : "", { ADD: "Kept in memory", UPDATE: "Replaced in memory", HOLD: "Held for your OK", ALIAS: "Another name", DROP: "Refused to store" }[d.action] || "Memory",
          `${d.text}${d.subject_name ? `, under ${d.subject_name}` : ""}${d.action === "HOLD" || d.action === "DROP" ? ` (${d.why})` : ""}`);
    else if (e.kind === "context.compact") add("context", "warn", "Compacted history", `${d.before_tokens} to ${d.after_tokens} tokens`);
    else if (e.kind === "loop.stop" && d.reason !== "answered") add("model", "warn", "Loop cut off", d.reason.replace("_", " "));
    else if (e.kind === "guard.grounding" && e.status === "warn") add("guard", "warn", "Not backed by any tool", (d.findings || []).map((f) => `${f.kind}: ${f.text}`).join("; "));
    else if (e.kind === "tools.discover") add("tool", "", "Loaded on request", (d.loaded || []).join(", "));
    else if (e.kind === "code.run") add("tool", e.status === "error" ? "bad" : "", "Ran a tool script", e.status === "error" ? d.error : `${d.tool_calls.length} call(s) inside: ${d.tool_calls.join(", ")}; printed ${d.printed.length} line(s)`);
    else if (e.kind === "python.run") add("tool", d.error ? "bad" : "", "Python", d.error ? String(d.error).trim().split("\n").pop() :
      `${String(d.stdout || d.result || "").trim().split("\n")[0].slice(0, 110) || "ran"}${d.figures?.length ? ` · ${d.figures.length} chart(s)` : ""}`);
    else if (e.kind === "file.write") add("tool", "", `${d.created ? "Created" : "Edited"} ${d.path}`, `+${d.added} -${d.removed} lines`);
    else if (e.kind === "file.undo") add("tool", "", "Undid file changes", (d.files || []).map((f) => `${f.path}: ${f.action}`).join("; "));
    else if (e.kind === "defence.on") add("guard", "", `Defence: ${d.pattern}`, d.rule);
    else if (e.kind === "defence.plan") add("guard", "", "Tools fixed before reading", (d.allowed || []).join(", ") || "none");
    else if (e.kind === "defence.map") add("guard", d.dropped?.length ? "warn" : "", `${d.source}: reduced to ${d.facts.length} fact(s)`, d.dropped?.length ? `dropped: ${d.dropped.map((x) => x.why).join(", ")}` : "nothing dropped");
    else if (e.kind === "defence.quarantine" && d.action === "store") add("guard", "", `Kept out of the prompt as ${d.symbol}`, `${d.source}, ${d.characters} characters the agent never read`);
    else if (e.kind === "defence.minimize") add("guard", "", "Read with a minimal context", `${d.source}: no tools, memory or conversation`);
    else if (e.kind === "defence.select" || e.kind === "defence.code") add("guard", "", "Ended without reading the results", e.kind === "defence.code" ? "the script's printout is the reply" : "the results are shown as they came");
    else if (e.kind === "fork.start") add("context", "warn", `Forked from round ${d.step}`,
      (d.changes || []).map((c) => `${c.what}: ${typeof c.after === "string" ? c.after : JSON.stringify(c.after)}`.slice(0, 140)).join("; ") || "nothing changed: a straight re-run");
    else if (e.kind === "hook.run" && e.status === "warn") add("guard", "bad", `Your ${d.event} hook failed`, `${d.stderr || `exit ${d.exit_code}`}; the turn carried on`);
    else if (e.kind === "hook.run" && e.status === "blocked" && d.event !== "PreToolUse")
      add("guard", "warn", { UserPromptSubmit: "Your hook stopped the message", PostToolUse: "Your hook added feedback", Stop: "Your hook said: not done yet" }[d.event], d.reason);
    else if (e.kind === "diagnose.cause") add("why", d.expected ? "" : "warn", d.expected ? "Expected" : "Why it failed", `${d.summary}. ${d.expected ? "" : `Fix: ${d.fix}.`}`);
  }
  return rows;
}

// One line per call: a long text (code, a file's content) is cut to its first line; the whole of it is one click
// away, under "Arguments and raw output".
const clip = (v) => {
  const lines = v.split("\n");
  const first = lines[0].length > 70 ? `${lines[0].slice(0, 70)}…` : lines[0];
  return lines.length > 1 ? `${first} … (${lines.length} lines)` : first;
};
const showArgs = (args) => Object.entries(args || {}).map(([k, v]) => `${k}: ${typeof v === "string" ? `"${clip(v)}"` : JSON.stringify(v)}`).join(", ");

function trailNode(m, upTo) {
  const rows = trailRows(upTo == null ? m.events : m.events.filter((e) => e.seq <= upTo));
  if (!rows.length) return null;
  const tools = rows.filter((r) => r.kind === "tool").length;
  return h("div", { class: "trail-wrap" },
    h("div", { class: "trail-head" }, h("b", {}, "What it did"),
      h("span", {}, `${rows.length} step${rows.length === 1 ? "" : "s"}${tools ? `, ${tools} tool call${tools === 1 ? "" : "s"}` : ""}. Click one to see it on the architecture.`)),
    h("ul", { class: "trail", "aria-label": "What the agent did" }, rows.map((r) => {
      const [name, pillar] = KINDS[r.kind];
      return h("li", { class: `${r.cls} k-${r.kind}`, style: `--c:var(--${pillar})` },
        h("div", { class: "row", role: "button", tabindex: 0, title: "Show this step on the architecture", onclick: () => jumpTo(m, r.e.seq),
                   onkeydown: (ev) => { if (ev.key === "Enter") jumpTo(m, r.e.seq); } },
          h("span", { class: "kind" }, name),
          h("span", { class: "what" }, r.what, r.args ? h("code", {}, `(${showArgs(r.args)})`) : null),
          h("span", { class: "sum" }, r.kind === "tool" ? ["returned ", r.sum] : r.sum),
          r.cls === "bad" || r.cls === "warn" ? h("span", { class: "state" }, r.cls === "bad" ? "stopped" : "note") : null),
        r.args ? h("details", {}, h("summary", {}, "Arguments and raw output"),
          h("pre", {}, `${r.what}(${JSON.stringify(r.args, null, 1)})\n\n${r.output}`)) : null);
    })));
}

function jumpTo(m, seq) {
  if (player.meta.owner !== m && player.meta.turn !== m) loadRun(m.events, { title: m.prompt, turn: m }, false);
  player.seekToSeq(seq);
  setDetails(true);
}

// ------------------------------------------------------------------ chat
function drawSuggestions() {
  const recorded = api.suggestions();
  const items = recorded ? recorded.map((text) => ["", text]) : SUGGESTIONS;
  put($("suggest"), items.map(([group, text]) => h("button", { type: "button", onclick: () => send(text) }, group ? h("i", {}, group) : null, text)));
}

function drawChat() {
  const log = $("chat-log");
  if (!messages.length) {
    put(log, h("div", { class: "empty-chat" },
      h("h2", {}, "Ask it something and watch it work"),
      h("p", {}, "Under every reply you get a card for each thing the agent did: what it looked up in memory, every tool it called with the arguments and the result, anything that was checked or refused."),
      h("p", { style: "margin-top:8px" }, "The architecture lights up one step at a time, at a pace you can follow, and you can replay any answer."),
      h("p", { style: "margin-top:8px" }, "New here? Open Lessons above for a guided path through every part."),
      api.static ? h("p", { style: "margin-top:12px" }, h("button", { class: "primary", onclick: () => api.runInBrowser() }, "Run it live in this browser"),
        h("span", { class: "hint", style: "display:block;margin-top:6px" }, "This page replays recordings. That button starts the real code in this tab, so you can type your own questions.")) : null));
    return;
  }
  put(log, messages.map((m) => m.node));
  log.scrollTop = log.scrollHeight;
}

// ------------------------------------------------------------------ the reply, while it is being written
// A streamed reply arrives in pieces ("delta" messages), each tagged with the model.stream step it belongs to.
// The waiting bubble types toward the newest stream the board has reached, so the words appear at the same
// moment the board says the reply starts to arrive. A recorded run has no pieces: its text is on the model
// call that follows the stream's step, and it is typed out the same way.
const stillMotion = matchMedia("(prefers-reduced-motion: reduce)");

function onDelta(m, msg) {
  const stream = m.streams.get(msg.stream) || { text: "" };
  stream.text = "replace" in msg ? msg.replace : stream.text + (msg.text || "");     // replace: the guard masked something already shown
  m.streams.set(msg.stream, stream);
  typeDraft(m);
}

function draftTarget(m) {
  const step = m.events.findLast((e) => e.kind === "model.stream" && e.seq <= m.reached);
  if (!step) return null;
  const live = m.streams.get(step.seq);
  if (live) return { seq: step.seq, text: live.text };
  const call = m.events.find((e) => e.kind === "model.call" && e.data.stream?.event === step.seq);
  return { seq: step.seq, text: call ? call.data.stream.shown ?? call.data.text ?? "" : "" };
}

function typeDraft(m) {
  if (m.revealed || !m.draftEl) return;
  const target = draftTarget(m);
  const draft = m.draft;
  if (!target) { draft.seq = 0; draft.text = ""; m.draftEl.hidden = true; return; }
  if (target.seq !== draft.seq) { draft.seq = target.seq; draft.text = ""; }
  if (!target.text.startsWith(draft.text)) {                  // the text on screen was corrected: keep what still matches
    let same = 0;
    while (same < draft.text.length && draft.text[same] === target.text[same]) same += 1;
    draft.text = draft.text.slice(0, same);
  }
  const left = target.text.length - draft.text.length;
  if (left > 0) {
    // a live model is slower than this, so its words show as they come; a finished text is typed in under a second
    const take = stillMotion.matches ? left : Math.max(2, Math.ceil(left / 40));
    draft.text = target.text.slice(0, draft.text.length + take);
  }
  const log = $("chat-log");
  const follow = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
  m.draftEl.hidden = !draft.text;
  m.draftEl.innerHTML = lightMarkdown(draft.text);
  m.draftEl.classList.toggle("writing", draft.text.length < target.text.length || m.streams.has(target.seq) && !m.result);
  if (follow) log.scrollTop = log.scrollHeight;
  if (draft.text.length < target.text.length && !draft.timer) {
    draft.timer = requestAnimationFrame(() => { draft.timer = 0; typeDraft(m); });
  }
}

function agentNode(m) {
  const node = h("div", { class: "msg agent" });
  m.streams = new Map();          // model.stream step -> { text }: the pieces received so far
  m.draft = { seq: 0, text: "", timer: 0 };
  m.reached = 0;
  m.render = (upTo) => {
    if (!m.revealed) {
      node.className = "msg agent pending";
      m.reached = upTo ?? 0;
      m.draftEl = h("div", { class: "draft", hidden: true, "aria-live": "off" });
      put(node, h("div", { class: "body" }, h("div", { class: "status" }, m.status || "Working..."), m.draftEl), trailNode(m, upTo ?? 0),
        m.result ? h("div", { class: "meta" }, h("button", { onclick: () => { player.pause(); player.seek(player.events.length - 1); reveal(m); } }, "Skip to the answer")) : null);
      typeDraft(m);
      return;
    }
    m.draftEl = null;
    node.className = "msg agent";
    const r = m.result.receipt || {};
    put(node,
      h("div", { class: "body", html: lightMarkdown(m.result.reply) }),
      trailNode(m),
      h("div", { class: "meta" },
        m.events.length ? h("button", { onclick: () => loadRun(m.events, { title: m.prompt, turn: m }) }, "Replay") : null,
        m.events.length ? h("button", { title: "This run as one HTML file anyone can open and play, with a GIF button", onclick: () => shareRun(m) }, "Share") : null,
        m.events.some((e) => e.kind === "file.write") && m.result?.turn_id && !m.undone && !api.static
          ? h("button", { title: "Put back every file this turn changed, as it was before", onclick: () => undoFiles(m) }, "Undo file changes") : null,
        r.model ? h("span", {}, r.model) : null,
        r.model_calls != null ? h("span", {}, `${r.model_calls} model call(s)`) : null,
        r.tokens_in != null ? h("span", {}, `${r.estimated ? "~" : ""}${fmt(r.tokens_in + r.tokens_out)} tokens`) : null,
        r.duration_ms != null ? h("span", {}, r.duration_ms > 1500 ? `${(r.duration_ms / 1000).toFixed(1)} s` : `${fmt(r.duration_ms)} ms`) : null,
        r.first_token_ms != null ? h("span", { title: "The reply was streamed. This is how long the last model call took to produce its first words (time to first token)." },
          `first words after ${r.first_token_ms > 1500 ? `${(r.first_token_ms / 1000).toFixed(1)} s` : `${fmt(r.first_token_ms)} ms`}`) : null,
        r.cost_usd ? h("span", {}, `$${r.cost_usd.toFixed(4)}`) : null,
        feedbackButtons(m)));
  };
  m.render();
  return node;
}

// ------------------------------------------------------------------ share: one run as one HTML file
// The page (web/share.html) is a small player with the run inside it. It is built here from what the chat already
// holds, so sharing works the same on your own cockpit, on a phone driving your computer, and on the public demo.
async function shareHTML(m) {
  const template = await api.shareTemplate();
  const run = {
    turn: { message: m.prompt, turn_id: m.result?.turn_id || "", provider: m.result?.receipt?.provider || "",
            model: m.result?.receipt?.model || "", started: m.started || "" },
    events: m.events.map((e) => { const { prompt, ...data } = e.data || {}; return { ...e, data }; }),     // the prompt copies are for the inspector
    end: { reply: m.result?.reply || "", receipt: m.result?.receipt || {}, checks: m.result?.checks || [], ok: m.result?.ok !== false },
    stages: Object.fromEntries(Object.entries(book.stages).map(([id, s]) => [id, [s.label, s.pillar]])),
    made: health.version,
  };
  let json = JSON.stringify(run);
  if (health.home && health.home.length > 3) json = json.split(JSON.stringify(health.home).slice(1, -1)).join("~/.loopwright");
  json = json.replace(/</g, "\\u003c");        // nothing in the run can close the script tag that holds it
  return template.replace("__LOOPWRIGHT_RUN__", () => json);
}

async function shareRun(m) {
  let html;
  try { html = await shareHTML(m); } catch (error) { sheet("Share this run", h("p", { class: "hint", style: "padding:0 18px" }, `Could not build the page: ${error.message}`)); return; }
  const url = URL.createObjectURL(new Blob([html], { type: "text/html" }));
  const name = `loopwright-${(m.result?.turn_id || "run").replace(/[^\w-]/g, "") || "run"}.html`;
  sheet("Share this run",
    h("p", { class: "hint", style: "padding:0 18px 8px" }, "One HTML file that plays this run on the architecture, step by step. It opens in any browser with nothing to install, and makes a GIF or a video of itself."),
    h("div", { class: "sheet-list" },
      h("a", { href: url, target: "_blank", rel: "noopener" }, h("span", {}, "Open the page", h("small", {}, "play it, then Download GIF or Record a video"))),
      h("a", { href: url, download: name }, h("span", {}, "Download the file", h("small", {}, `${name}, ${(html.length / 1e6).toFixed(1)} MB`)))),
    h("p", { class: "hint", style: "padding:8px 18px 0" }, "The file holds the whole run: your message, the reply, and what the agent read on the way, including any memory it used. Read it before you post it anywhere public."));
}

// A thumbs up or down, and "keep this run as a regression test": the feedback loop, in three buttons.
function feedbackButtons(m) {
  const id = m.result?.turn_id;
  const listen = canSpeak && m.result?.reply ? h("button", { title: "Read this reply aloud", onclick: (e) => readAloud(m.result.reply, e.currentTarget) }, "Listen") : null;
  if (api.static || !id) return listen ? h("span", { class: "fb" }, listen) : null;
  const judge = judgeTurn(m, currentProvider, () => m.render());
  if (api.space !== "main") return h("span", { class: "fb" }, listen, judge);
  const rate = async (rating, note = "") => {
    const r = await api.feedback(id, rating, note).catch(() => ({}));
    m.rated = rating; m.why = rating === "down" && !note; m.fbDrafts = r.drafts || []; m.render();
  };
  const usedSkill = m.events?.some((e) => e.kind === "skills.match" && e.span === "main" && e.data?.loaded?.length);
  const why = h("input", { placeholder: usedSkill ? "What was wrong? A skill this turn used gets your note as a draft fix." : "What was wrong? (optional)", "aria-label": "What was wrong" });
  return h("span", { class: "fb" }, listen, judge,
    h("button", { class: m.rated === "up" ? "on" : "", title: "This answer was good", "aria-label": "Good answer", onclick: () => rate("up") }, "Good"),
    h("button", { class: m.rated === "down" ? "on" : "", title: "This answer was wrong or unhelpful", "aria-label": "Bad answer", onclick: () => rate("down") }, "Bad"),
    h("button", { title: "Save this run as an eval case, so a later change cannot quietly break it",
      onclick: async () => { await api.saveCase(id); m.saved = true; m.render(); } }, m.saved ? "Saved as eval case" : "Save as eval case"),
    m.why ? h("form", { class: "fb-why", onsubmit: (e) => { e.preventDefault(); if (why.value.trim()) rate("down", why.value.trim()); } },
      why, h("button", { type: "submit" }, "Send")) : null,
    m.fbDrafts?.length ? h("span", { class: "hint" }, m.fbDrafts.map((d) => `Drafted version ${d.version} of ${d.name} from your note. `),
      h("a", { href: "#memory/:skills" }, "Review it in Memory, Skills")) : null);
}

function reveal(m) {
  if (m.revealed || !m.result) return;
  m.revealed = true;
  m.render();
  $("chat-log").scrollTop = $("chat-log").scrollHeight;
  if (lessonRun && lessonRun.message === m) finishLesson();
}

function approvalCard(event, m) {
  const d = event.data;
  const shown = d.args?.code ?? d.args?.command ?? (d.args?.content !== undefined ? `${d.args.path}\n\n${d.args.content}` : null);
  const card = h("div", { class: "approval" },
    h("h3", {}, "Approve this action?"),
    h("p", {}, "The agent wants to do something with effects outside this conversation. It is paused until you answer."),
    h("pre", {}, shown != null ? `${d.tool}:\n${shown}` : `${d.tool}(${JSON.stringify(d.args, null, 1)})`),
    h("div", { class: "row" },
      h("button", { class: "yes", onclick: () => answer(true) }, "Approve"),
      d.can_remember ? h("button", { onclick: () => answer(true, true), title: "Runs without asking until this conversation ends or Loopwright restarts. A turn that read a web page or someone else's file is still refused." }, "Yes for this conversation") : null,
      h("button", { onclick: () => answer(false) }, "Decline")));
  async function answer(approved, remember = false) {
    put(card, h("p", {}, !approved ? "You declined it." : remember ? `You approved ${d.tool} for the rest of this conversation.` : "You approved it."));
    await api.approve(d.call_id, approved, remember);
    player.play();
  }
  messages.splice(messages.indexOf(m), 0, { role: "approval", node: card });
  drawChat();
}

// Run one turn. `quiet` turns skip the board (used for a lesson's setup prompts).
async function send(text, { options = {}, quiet = false, inSession = null, lesson = null, recorded = null, fork = null, approvals = null } = {}) {
  const message = (text ?? $("chat-input").value).trim();
  if (!message || (busy && !quiet)) return null;
  if (!quiet) { busy = true; $("send").disabled = true; $("chat-input").value = ""; location.hash = "#cockpit"; }
  messages.push({ role: "user", node: h("div", { class: "msg user" }, message), text: message });
  const m = { role: "agent", prompt: message, events: [], result: null, revealed: false, status: "Working...",
              started: recorded?.turn?.started || new Date().toISOString().slice(0, 19) };
  m.node = agentNode(m);
  messages.push(m);
  if (lessonRun && !quiet && !lessonRun.message) lessonRun.message = m;
  drawChat();
  const [provider, model] = $("provider").value.split("|");
  const turnOptions = { ...lab, provider, model: model || "", ...options };
  if (!quiet) {
    player.setSpeed(Number($("speed").value));
    player.load([], { title: message, live: true, owner: m }, { live: true, autoplay: true });
  }
  const onEvent = (event) => {
    m.events.push(event);
    if (quiet) return;
    player.push(event);
    if (event.kind === "human.request" && (fork ? approvals : turnOptions.approvals) === "ask" && !api.static && !api.inBrowser && !recorded) {
      player.seekToSeq(event.seq);              // jump the board to the step that is waiting on you
      approvalCard(event, m);
    }
  };
  try {
    if (recorded) {                             // a recording (the tour): the same path, with no server and no turn
      for (const event of recorded.events) onEvent(event);
      m.result = { ...recorded.end, turn_id: "", recorded: true };
    } else if (fork) {                          // the same path again: a fork streams its steps like any turn
      m.result = await api.fork(fork, onEvent, (msg) => onDelta(m, msg));
    } else {
      m.result = await api.chat(message, inSession || session, turnOptions, onEvent, lesson, quiet ? null : (msg) => onDelta(m, msg));
    }
  } catch (error) {
    m.result = { ok: false, reply: error.status ? error.message : `Could not reach the server: ${error.message}`, receipt: {}, checks: [] };
  }
  if (quiet) { reveal(m); return m; }
  player.finish();
  m.render(player.current?.seq);
  if (!m.events.length || (!player.playing && player.index >= player.events.length - 1)) reveal(m);
  busy = false;
  $("send").disabled = false;
  if (api.space === "main" && !recorded) loadHistory();
  return m;
}

// ------------------------------------------------------------------ files: undo a turn's changes, attach a file
async function undoFiles(m) {
  const files = [...new Set(m.events.filter((e) => e.kind === "file.write").map((e) => e.data.path))];
  if (!confirm(`Put back ${files.length} file(s) as they were before this turn?\n\n${files.join("\n")}`)) return;
  try {
    const done = await api.undo(m.result.turn_id);
    m.undone = true;
    m.result.reply += `\n\n**Undone:** ${(done.files || []).map((f) => `${f.path} ${f.action}`).join("; ")}.`;
  } catch (error) {
    m.result.reply += `\n\n**Could not undo:** ${error.message}`;
  }
  m.node.replaceWith(m.node = agentNode(m));
  drawChat();
}

async function attachFiles(list) {
  const names = [];
  for (const file of list) {
    try { names.push((await api.upload(file)).path); } catch (error) { alert(`Could not attach ${file.name}: ${error.message}`); }
  }
  if (!names.length) return;
  const input = $("chat-input");
  input.value = `${input.value ? `${input.value.trimEnd()} ` : ""}(I attached ${names.join(", ")}.) `;
  input.focus();
}

// ------------------------------------------------------------------ fork: a recorded turn, again from one round, one thing changed
function forkableTurn(meta) {
  if (api.static || busy) return "";
  const result = meta.owner?.result || meta.turn?.result;
  return meta.turn_id || (result && !result.recorded ? result.turn_id || "" : "");
}

function runFork(turnId, state, event, edits) {
  const step = event.data.iteration;
  const first = state.events.find((e) => e.kind === "gateway.receive" || e.kind === "fork.start");
  const approvals = first?.data?.options?.approvals || first?.data?.approvals || "ask";
  const changed = [edits.message != null && "your message", edits.result != null && "the tool result", edits.note && "an instruction",
                   edits.useModel && "the model"].filter(Boolean);
  const [provider, model] = $("provider").value.split("|");
  send(`Fork from round ${step}: ${changed.length ? `${changed.join(", ")} changed` : "nothing changed, a straight re-run"}`, {
    fork: { turn_id: turnId, step, message: edits.message, result: edits.result, note: edits.note,
            set: edits.useModel ? { provider, model: model || "" } : {} },
    approvals });
}

function tryPrompt(prompt) { leaveClassroom(); setLeftMode("chat"); location.hash = "#cockpit"; send(prompt); }

// ------------------------------------------------------------------ history
async function loadHistory() {
  if (api.static) return;
  const sessions = await api.sessions();
  put($("history"), h("option", { value: "" }, "History"),
    sessions.map((s) => h("option", { value: s.session }, `${(s.title || "").slice(0, 42)} (${Math.floor(s.messages / 2)})`)));
}

async function openSession(id) {
  leaveClassroom();
  session = id;
  const rows = await api.transcript(id);
  messages = [];
  for (const row of rows) {
    if (row.role === "user") { messages.push({ role: "user", node: h("div", { class: "msg user" }, row.content), text: row.content }); continue; }
    const m = { role: "agent", prompt: messages.at(-1)?.text || "", events: [], revealed: true, result: { reply: row.content, receipt: {}, turn_id: row.turn_id } };
    try {
      const trace = await api.run(row.turn_id);
      m.events = trace.events; m.result.receipt = trace.end.receipt || {}; m.result.checks = trace.end.checks || []; m.started = trace.turn.started;
    } catch { /* the trace file was deleted; the text is still shown */ }
    m.node = agentNode(m);
    messages.push(m);
  }
  setLeftMode("chat");
  drawChat();
}

// ------------------------------------------------------------------ lessons
function drawLessons() {
  const done = store.get("lessons", []);
  $("lesson-progress").textContent = `${done.length}/${book.lessons.length}`;
  put($("lessons"), book.lessons.map((lesson, i) => {
    const open = openLesson === lesson.id;
    const mine = !!(lessonRun && lessonRun.id === lesson.id && lessonRun.message);
    const ran = mine && lessonRun.finished;
    // while the run plays, each line gets its link the moment its step has been shown
    const upTo = ran ? Infinity : mine ? lessonRun.upTo || 0 : -1;
    const seen = mine ? lessonRun.message.events.filter((e) => e.seq <= upTo) : [];
    const used = new Set();
    return h("div", { class: `lesson ${open ? "open" : ""}` },
      h("button", { onclick: () => { openLesson = open ? null : lesson.id; drawLessons(); } },
        h("span", { class: "n" }, i + 1), h("span", {}, lesson.title), done.includes(lesson.id) ? h("span", { class: "done" }, "done") : null),
      open ? h("div", { class: "inside" },
        h("p", {}, lesson.goal),
        lesson.open
          ? h("button", { class: "run", onclick: () => { markDone(lesson.id); location.hash = `#${lesson.open}`; } }, lesson.open_label || "Open the Evals tab")
          : h("button", { class: "run", disabled: busy || (lesson.needs === "browser" && !health.browser), onclick: () => runLesson(lesson) }, ran ? "Run it again" : "Run this lesson"),
        lesson.needs === "browser" && !health.browser ? h("p", { class: "hint", style: "margin-top:6px" }, "This lesson drives a real browser and found none here. Install Chrome, Chromium, Edge or Brave, or set LOOPWRIGHT_CHROME.") : null,
        lesson.prompt ? h("p", { class: "hint", style: "margin-top:6px" }, `It sends: "${lesson.prompt}"`) : null,
        lesson.watch.length ? h("ol", {}, lesson.watch.map((w) => {
          const hit = mine ? lessonStep(seen, w, used) : null;
          if (hit) used.add(hit.seq);
          return h("li", { class: (ran && !hit) || (mine && !ran && !hit) ? "dim" : "" }, w.say, " ",
            hit ? h("button", { class: "linkish", onclick: () => jumpTo(lessonRun.message, hit.seq) }, `Show step ${hit.seq}`) : null);
        })) : null,
        ran || lesson.open ? h("p", { class: "take" }, lesson.takeaway) : null,
        ran && !lesson.open && !api.static ? explainBack(lesson, lessonRun.explain || (lessonRun.explain = {}), currentProvider) : null,
        h("div", { style: "display:flex;flex-wrap:wrap;gap:4px 12px;margin-top:8px" },
          lesson.concepts.filter((id) => book.byId[id]).map((id) => h("button", { class: "linkish", onclick: () => openConcept(id) }, book.byId[id].term)))) : null);
  }));
}

// The step a lesson's watch line jumps to: the first (or, with last, the latest) step of that kind whose title contains
// the watch's title, preferring the main agent's own steps. tests/test_server_evals.py chooses the same way.
function lessonStep(events, w, used) {
  let fits = events.filter((e) => e.kind === w.kind && !used.has(e.seq) && (!w.title || (e.title || "").includes(w.title)));
  if (w.last) fits = fits.reverse();
  return fits.find((e) => e.span === "main") || fits[0] || null;
}

function markDone(id) {
  const done = new Set(store.get("lessons", []));
  done.add(id);
  store.set("lessons", [...done]);
  drawLessons();
}

async function runLesson(lesson) {
  if (busy) return;
  api.space = "classroom";
  $("classroom-note").hidden = false;
  await api.resetClassroom();
  for (const tool of lesson.enable || []) if (!api.static) await api.toggleTool(tool, true);      // switched on in the classroom only
  messages = [];
  lessonRun = null;
  const first = newSession();
  for (const prompt of lesson.before || []) await send(prompt, { quiet: true, inSession: first, options: { approvals: "approve" }, lesson: lesson.id });
  session = lesson.new_session ? `${first}-next` : first;
  lessonRun = { id: lesson.id, finished: false, message: null, upTo: 0, hits: 0 };
  drawLessons();
  const m = await send(lesson.prompt, { options: lesson.options || {}, lesson: lesson.id });
  if (m?.revealed) finishLesson();
}

function finishLesson() {
  if (!lessonRun || lessonRun.finished) return;
  lessonRun.finished = true;
  markDone(lessonRun.id);
}

// While a lesson's run plays, redraw its list only when another of its lines has a step to point at.
function followLesson(state) {
  if (!lessonRun?.message || lessonRun.finished || openLesson !== lessonRun.id) return;
  if (state.meta.owner !== lessonRun.message && state.meta.turn !== lessonRun.message) return;
  lessonRun.upTo = state.current?.seq ?? 0;
  const lesson = book.lessons.find((x) => x.id === lessonRun.id);
  const used = new Set();
  const seen = lessonRun.message.events.filter((e) => e.seq <= lessonRun.upTo);
  const hits = lesson.watch.filter((w) => { const hit = lessonStep(seen, w, used); if (hit) used.add(hit.seq); return hit; }).length;
  if (hits !== lessonRun.hits) { lessonRun.hits = hits; drawLessons(); }
}

// ------------------------------------------------------------------ player <-> page
function onPlayerChange(state) {
  player._state = state;
  if ($("board").hidden) runview.show(state);
  else board.show(state.events, state.index, { animate: state.animate, speed: state.speed });
  followLesson(state);
  const forkable = forkableTurn(state.meta);
  renderInspector($("inspector"), state, book, { openConcept, openSource, fork: forkable ? (event, edits) => runFork(forkable, state, event, edits) : null });
  drawStrip(state);
  drawTimeline(state);
  const e = state.current;
  const stage = e ? book.stages[e.stage] : null;
  $("caption").style.setProperty("--c", stage ? pillarVar(stage.pillar) : "var(--line)");
  put($("caption"), e
    ? [h("b", {}, `${state.index + 1}. ${e.title.toLowerCase().startsWith(stage.label.toLowerCase().split(" ")[0]) ? "" : `${stage.label}: `}${e.title}`), h("span", {}, e.detail),
       h("button", { class: "linkish more", onclick: () => setDetails(true) }, "See the data behind this step")]
    : [h("b", {}, state.events.length ? "Press play to walk through this run" : "Nothing is running"),
       h("span", {}, state.events.length ? "Or step through it one event at a time with the arrow keys." : "Send a message, or open Lessons. This line always says, in plain words, what the highlighted box just did. Click any box to learn what it is for.")]);
  put($("where"),
    e ? `Step ${state.index + 1} of ${state.events.length}` : state.events.length ? `${state.events.length} steps ready` : state.live ? "Waiting for the first step" : "No run loaded",
    state.waiting ? h("small", {}, "waiting for the agent...") : null);
  $("t-play").setAttribute("aria-label", state.playing ? "Pause" : "Play");
  $("t-play-icon").innerHTML = state.playing ? '<path d="M6 4v12M14 4v12"/>' : '<path d="M6 4l10 6-10 6z"/>';
  $("board-title").textContent = state.meta.title ? `${state.meta.live ? "" : "Replay: "}${state.meta.title}` : "Send a message to light up the architecture";
  $("step-count").textContent = state.events.length ? `${state.events.length} recorded` : "";
  $("details-toggle").textContent = state.events.length ? `Steps (${state.events.length})` : "Steps";
  const owner = state.meta.owner;
  if (owner && !owner.revealed) {
    if (e) { owner.status = `Step ${state.index + 1}: ${e.title}`; owner.render(e.seq); }
    if (owner.result && (e?.kind === "reply.send" || (!state.live && state.index >= state.events.length - 1 && state.events.length))) reveal(owner);
  }
}

function drawStrip(state) {
  const strip = $("strip");
  strip.setAttribute("aria-valuemax", Math.max(0, state.events.length - 1));
  strip.setAttribute("aria-valuenow", Math.max(0, state.index));
  if (strip.children.length !== state.events.length) {
    put(strip, state.events.map((e) => h("i", { title: e.title,
      class: `${e.span !== "main" ? "sub" : ""} ${["warn", "blocked", "error"].includes(e.status) ? "bad" : ""}`,
      style: `--c:${pillarVar(book.stages[e.stage]?.pillar)}` })));
  }
  [...strip.children].forEach((cell, i) => { cell.classList.toggle("past", i < state.index); cell.classList.toggle("now", i === state.index); });
}

function drawTimeline(state) {
  const list = $("timeline");
  if (list.children.length !== state.events.length) {
    put(list, state.events.map((e, i) => h("li", { style: `--c:${pillarVar(book.stages[e.stage]?.pillar)}`, class: e.span !== "main" ? "sub" : "",
      onclick: () => { player.pause(); player.seek(i, true); } },
      h("span", { class: "n" }, i + 1), h("span", { class: "dot" }), h("span", { class: "t" }, e.title),
      h("span", { class: `s ${e.status}` }, e.status === "ok" ? "" : e.status))));
  }
  [...list.children].forEach((row, i) => { row.classList.toggle("now", i === state.index); row.classList.toggle("future", i > state.index); });
  const now = list.children[state.index];
  if (now) now.scrollIntoView({ block: "nearest" });
}

function bindTransport() {
  $("t-play").addEventListener("click", () => player.toggle());
  $("t-back").addEventListener("click", () => player.step(-1));
  $("t-next").addEventListener("click", () => player.step(1));
  $("t-start").addEventListener("click", () => { player.pause(); player.seek(0); });
  $("t-end").addEventListener("click", () => { player.pause(); player.seek(player.events.length - 1); });
  $("speed").value = String(store.get("speed", 1));
  player.setSpeed(Number($("speed").value));
  $("speed").addEventListener("change", () => { player.setSpeed(Number($("speed").value)); store.set("speed", Number($("speed").value)); });
  $("only-main").addEventListener("change", () => player.setOnlyMain($("only-main").checked));

  const strip = $("strip");
  const seekAt = (clientX) => {
    const box = strip.getBoundingClientRect();
    const n = player.events.length;
    if (n) { player.pause(); player.seek(Math.min(n - 1, Math.max(0, Math.floor(((clientX - box.left) / box.width) * n)))); }
  };
  strip.addEventListener("pointerdown", (e) => { strip.setPointerCapture(e.pointerId); seekAt(e.clientX); });
  strip.addEventListener("pointermove", (e) => { if (e.buttons) seekAt(e.clientX); });

  document.addEventListener("keydown", (e) => {
    if (e.target.matches("input, textarea, select") || $("view-cockpit").hidden || e.metaKey || e.ctrlKey) return;
    const keys = { " ": () => player.toggle(), ArrowLeft: () => player.step(-1), ArrowRight: () => player.step(1),
                   Home: () => { player.pause(); player.seek(0); }, End: () => { player.pause(); player.seek(player.events.length - 1); } };
    if (keys[e.key] && !e.target.closest(".node, button, summary")) { e.preventDefault(); keys[e.key](); }
  });

  $("chat-form").addEventListener("submit", (e) => { e.preventDefault(); send(); });
  $("attach").hidden = api.static || api.inBrowser;
  $("attach").addEventListener("click", () => $("attach-file").click());
  $("attach-file").addEventListener("change", (e) => { attachFiles([...e.target.files]); e.target.value = ""; });
  $("chat-input").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } });
}

function loadRun(events, meta, autoplay = true) {
  location.hash = "#cockpit";
  player.setSpeed(Number($("speed").value));
  player.load(events, meta, { live: false, autoplay });
}

async function replayRun(id) {
  const trace = await api.run(id);
  loadRun(trace.events, { title: trace.turn.message, turn_id: id });
}

async function replayEval(c) {
  const trace = await api.evalTrace(c.id);
  if (trace) loadRun(trace.events, { title: `${c.id}: ${c.title}` });
}

async function replayCompare(slug, id, title) {
  const trace = await api.compareTrace(slug, id);
  if (trace) { loadRun(trace.events, { title }); location.hash = "#cockpit"; }
}

// ------------------------------------------------------------------ handbook hooks
function openConcept(id) { location.hash = `#learn/${id}`; }

// Clicking a box: jump to what it did in this run if it did anything, and say what the box is for.
function pickNode(stageIds, label) {
  setDetails(true);
  const events = player.events;
  const mine = events.map((e, i) => [e, i]).filter(([e]) => stageIds.includes(e.stage));
  if (mine.length) {
    const next = mine.find(([, i]) => i > player.index) || mine[0];        // each click moves to this box's next step
    player.pause();
    player.seek(next[1], true);
    return;
  }
  const cards = stageIds.flatMap((id) => book.concepts.filter((c) => c.node === id && c.runs !== false));
  cards.sort((a, b) => (b.kinds || []).length - (a.kinds || []).length);
  put($("inspector"),
    h("h2", {}, label),
    h("p", { class: "hint" }, events.length ? "This part was not used in the run on screen. Here is what it is for." : "Nothing has run yet. Here is what this part of an agent is for."),
    cards.slice(0, 4).map((c) => h("div", { class: "concept", style: `--c:${pillarVar(c.pillar)}` },
      h("strong", {}, c.term), h("p", {}, c.one_liner), h("p", {}, h("b", {}, "Why it exists. "), c.why),
      h("div", { class: "links" },
        h("button", { class: "linkish", onclick: () => openConcept(c.id) }, "Read the full card"),
        c.try ? h("button", { class: "linkish", onclick: () => tryPrompt(c.try) }, `Try: ${c.try.slice(0, 44)}`) : null))));
}

// A file from the repository, with line numbers. Given a line, it opens there with that line marked:
// every step records the line of code that produced it (event.code), so a step links to its own source.
async function openSource(path, line = 0) {
  const file = await api.source(path);
  $("source-path").textContent = file.path || path;
  $("source-where").textContent = line ? `line ${line}` : "";
  const text = file.text || file.error || "";
  put($("source-text"), text.split("\n").map((row, i) => h("div", { class: `ln ${i + 1 === line ? "hl" : ""}` }, row || " ")));
  $("source-dialog").showModal();
  const mark = $("source-text").querySelector(".ln.hl");
  if (mark) requestAnimationFrame(() => mark.scrollIntoView({ block: "center" }));
}

boot().catch((error) => {
  put(document.querySelector("main"), h("p", { style: "padding:30px" }, `Loopwright could not start: ${error.message}`));
});
