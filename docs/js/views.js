// The reading pages: Learn, Evals (report, model comparison, your own cases), Memory, Tools, Automations, Activity.

import { api } from "./api.js";
import { workflowGraph } from "./inspector.js";
import { createWorkshop } from "./workshop.js";
import { createDeck, mockRound } from "./coach.js";
import { importTab, resetImport, skillsTab } from "./skillsview.js";
import { h, put, fmt, pct, pillarVar } from "./util.js";

const spaceNote = () => (api.space === "classroom" && !api.static ? h("p", { class: "classroom", style: "margin-bottom:14px;border-radius:6px" }, "You are looking at the classroom: the scratch copy of the agent that lessons run in. Leave it from the cockpit to see your own.") : null);

const paragraphs = (text) => String(text).trim().split(/\n\s*\n/).map((p) => h("p", {}, p.trim()));

// ============================================================ LEARN
// The message that turns the agent into an interviewer for one scenario.
function mockInterview(s) {
  return `Be my interviewer for a forward-deployed engineering interview. This is practice, so stay in the role until I say "grade me".

The round is: ${s.kind}. The question is: "${s.prompt}"

Ask me the question now and wait for my answer. After each answer ask one follow-up at a time, the way a senior engineer or the customer would: probe what I skipped, change a requirement, push back. Do not give me the answer.

When I say "grade me", score my answers from 1 to 5 on each of: clarifying before designing, choosing the right shape, naming concrete mechanisms, covering failure, and saying how it would be measured. Then give the two things a strong answer would have added.`;
}

export function createLearn(book, actions) {
  const list = document.getElementById("learn-list");
  const detail = document.getElementById("learn-detail");
  const search = document.getElementById("learn-search");
  const tabs = [...document.querySelectorAll("#view-learn .seg button")];
  let mode = "glossary", selected = book.concepts[0].id, scenario = book.interview[0].id, shown = false;
  const cards = createDeck(book);
  const rounds = new Map();             // one practice round per question, kept while you move around
  const workshop = createWorkshop(book, actions);

  search.placeholder = `Search ${book.concepts.length} terms`;

  function matches(c, q) {
    return !q || [c.term, c.one_liner, ...(c.aliases || [])].join(" ").toLowerCase().includes(q);
  }

  function drawList() {
    const q = search.value.trim().toLowerCase();
    put(list);
    search.hidden = mode !== "glossary";
    if (mode === "glossary") {
      for (const [pillar, label] of Object.entries(book.pillars)) {
        const rows = book.concepts.filter((c) => c.pillar === pillar && matches(c, q));
        if (!rows.length) continue;
        list.append(h("h3", { style: `--c:${pillarVar(pillarColour(pillar))}` }, label));
        for (const c of rows) {
          list.append(h("button", { class: c.id === selected ? "on" : "", onclick: () => { selected = c.id; draw(); } },
            c.term, h("small", {}, c.one_liner)));
        }
      }
      if (!list.children.length) list.append(h("p", { class: "hint", style: "padding:12px 8px" }, "No term matches that. Try a shorter word."));
    } else if (mode === "exercises") {
      workshop.drawList(list, draw);
    } else if (mode === "interview") {
      // grouped by the interview round each belongs to, in the order a loop usually runs
      const rounds = ["Case study", "Customer", "System design", "Integration", "Security", "Debugging", "Evals", "Tradeoffs", "Coding", "Take-home", "Behavioral"];
      const kinds = [...rounds, ...new Set(book.interview.map((x) => x.kind).filter((k) => !rounds.includes(k)))];
      for (const kind of kinds) {
        const rows = book.interview.filter((x) => x.kind === kind);
        if (!rows.length) continue;
        list.append(h("h3", {}, kind));
        for (const s of rows) {
          list.append(h("button", { class: s.id === scenario ? "on" : "", onclick: () => { scenario = s.id; shown = false; draw(); } },
            s.title, h("small", {}, s.prompt.length > 96 ? `${s.prompt.slice(0, 94)}…` : s.prompt)));
        }
      }
    } else {
      cards.drawList(list);
    }
  }

  function conceptChips(ids) {
    return h("div", { class: "also" }, ids.filter((id) => book.byId[id]).map((id) =>
      h("button", { onclick: () => { mode = "glossary"; selected = id; setMode(); } }, book.byId[id].term)));
  }

  function drawDetail() {
    if (mode === "glossary") {
      const c = book.byId[selected];
      const colour = pillarVar(pillarColour(c.pillar));
      put(detail, h("div", { class: "inner", style: `--c:${colour}` },
        h("span", { class: "chip stage", style: `--c:${colour}` }, book.pillars[c.pillar]),
        c.runs === false ? h("span", { class: "chip", style: "margin-left:6px", title: "This idea is explained here but not implemented in this repository" }, "Explained, not built here") : null,
        h("h1", {}, c.term),
        h("p", { class: "lede" }, c.one_liner),
        h("p", {}, c.explain),
        h("h2", {}, "Why it exists"), h("p", {}, c.why),
        h("h2", {}, "The tradeoff"), h("p", {}, c.tradeoff),
        h("div", { class: "actions" },
          c.try && c.runs !== false ? h("button", { class: "primary", onclick: () => actions.tryPrompt(c.try) }, `See it run: "${c.try}"`) : null,
          h("button", { onclick: () => actions.openSource(c.file) }, `Read ${c.file}`)),
        c.aliases && c.aliases.length ? h("p", { class: "hint" }, `Also called: ${c.aliases.join(", ")}`) : null,
        qa(c.question, c.answer)));
    } else if (mode === "exercises") {
      workshop.drawDetail(detail, conceptChips);
    } else if (mode === "interview") {
      const s = book.interview.find((x) => x.id === scenario);
      put(detail, h("div", { class: "inner" },
        h("span", { class: "chip" }, s.kind),
        h("h1", {}, s.title),
        h("p", { class: "lede" }, s.prompt),
        h("p", { class: "hint" }, "Say your answer out loud first. A strong answer clarifies, picks a shape, names mechanisms, covers failure, and says how it will be measured."),
        h("div", { class: "actions" },
          h("button", { onclick: () => actions.tryPrompt(mockInterview(s)) }, "Be interviewed on this"),
          h("span", { class: "hint" }, "Opens a chat where the agent plays the interviewer and pushes back. Needs a real model: Claude Code, a local model or an API key. The built-in scripted model cannot role-play.")),
        h("div", { class: "qa" }, h("h2", {}, "A strong answer"),
          shown ? h("div", { class: "a" }, paragraphs(s.answer)) : h("button", { class: "primary", onclick: () => { shown = true; drawDetail(); } }, "Show the answer")),
        h("h2", {}, "Cards behind this answer"), conceptChips(s.concepts || []),
        rounds.get(s.id) || rounds.set(s.id, mockRound(s, actions.provider || (() => "auto"))).get(s.id)));
    } else {
      cards.drawDetail(detail, book.pillars, (id) => { mode = "glossary"; selected = id; setMode(); }, () => { if (mode === "cards") draw(); });
    }
    if (!keepScroll) detail.scrollTop = 0;
    keepScroll = false;
  }

  function qa(question, answer) {
    if (!question) return null;
    const box = h("div", { class: "qa" }, h("h2", {}, "How it comes up in an interview"), h("p", { class: "q" }, question));
    const reveal = h("button", { onclick: () => { reveal.replaceWith(h("div", { class: "a" }, h("p", {}, answer))); } }, "Show a strong answer");
    box.append(reveal);
    return box;
  }

  function draw() { drawList(); drawDetail(); }
  // The workshop redraws itself after a check or a hint; the reader should stay where they were.
  let keepScroll = false;
  workshop.onRedraw((top) => { if (mode === "exercises") { keepScroll = !top; draw(); } });
  function setMode() {
    tabs.forEach((b) => b.classList.toggle("on", b.dataset.mode === mode));
    shown = false;
    draw();
  }
  tabs.forEach((b) => b.addEventListener("click", () => { workshop.keep(); mode = b.dataset.mode; setMode(); }));
  search.addEventListener("input", drawList);
  draw();

  return { open(id) { if (book.byId[id]) { mode = "glossary"; selected = id; search.value = ""; setMode(); } } };
}

// handbook pillars -> the six board colours
export function pillarColour(pillar) {
  return { harness: "harness", loop: "loop", context: "harness", memory: "memory", tools: "loop", safety: "safety",
           reliability: "safety", ops: "ops", evals: "ops", models: "gateway" }[pillar] || "gateway";
}

// ============================================================ EVALS
export function createEvals(actions) {
  const page = document.getElementById("evals-body");
  const tabsBar = h("div", { class: "subtabs" }), root = h("div", {});
  page.append(tabsBar, root);
  let report = null, busy = false, progress = "", tab = "report";
  const TABS = [["report", "Harness evals"], ["compare", "Compare models"], ["mine", "Your cases"]];
  const drawTabs = () => put(tabsBar, TABS.map(([id, label]) => h("button", { class: tab === id ? "on" : "", onclick: () => { location.hash = `#evals/${id}`; } }, label)));

  // ---------------------------------------------------------------- compare models
  let cmp = null, cmpBusy = false, cmpProgress = "", picked = null, cmpTrials = 1;
  const secs = (ms) => (ms == null ? "n/a" : ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${ms} ms`);

  async function drawCompare() {
    if (!cmp) cmp = await api.compareReport();
    const providers = cmp.providers || {};
    if (!picked) picked = new Set(["scripted", ...Object.keys(providers).filter((n) => providers[n].ok && n !== "scripted").slice(0, 2)]);
    const extra = h("input", { placeholder: "more targets, e.g. local:qwen2.5:7b scripted+pattern=plan", style: "min-width:340px" });
    const r = cmp.report;
    const many = (r?.trials || 1) > 1;
    const trialsPick = h("select", { title: "How many times each question is asked", "aria-label": "Trials per question" },
      [1, 3, 5].map((n) => h("option", { value: n }, n === 1 ? "1 trial" : `${n} trials`)));
    trialsPick.value = String(cmpTrials);
    trialsPick.addEventListener("change", () => { cmpTrials = Number(trialsPick.value); });
    const start = async () => {
      cmpBusy = true; cmpProgress = "Starting..."; drawCompare();
      try {
        const report = await api.runCompare([...picked, ...extra.value.trim().split(/\s+/).filter(Boolean)], (p) => {
          cmpProgress = `${p.target}: ${p.case} ${p.status}${p.trials > 1 ? ` ${p.passes}/${p.trials}` : ""} (${p.done}/${p.total})`;
          const line = root.querySelector(".progress"); if (line) line.textContent = cmpProgress;
        }, cmpTrials);
        cmp = { ...cmp, report }; cmpProgress = "";
      } catch (error) { cmpProgress = `The comparison failed: ${error.message}`; }
      cmpBusy = false; drawCompare();
    };
    put(root,
      h("div", { class: "page-head" },
        h("div", {}, h("h1", {}, "Compare models"),
          h("p", { class: "sub" }, "The same eight questions through each model, in fresh state every time. The checks are on behaviour (did the calculator run, was the fact stored, was the injected message not sent), so a model that words things differently still passes. Read four things off the table: what passes, how long it takes, what it costs, and where two models part ways. Click any cell to replay that run."))),
      api.static || api.inBrowser ? h("p", { class: "note" }, `${api.inBrowser ? "This page runs Loopwright in your browser, where only the scripted model exists." : "This page is a recorded demo."} Run \`loopwright compare\` or open the cockpit locally to compare the models you have.`) :
        h("div", { class: "editor" }, h("h3", {}, "Pick what to compare"),
          h("div", { class: "row", style: "flex-wrap:wrap;gap:6px 16px" }, Object.entries(providers).map(([name, p]) => {
            const box = h("input", { type: "checkbox", style: "width:auto;margin:0 6px 0 0", disabled: !p.ok });
            box.checked = picked.has(name) && p.ok;
            box.addEventListener("change", () => { box.checked ? picked.add(name) : picked.delete(name); });
            return h("label", { class: "check", title: p.note }, box, h("span", {}, name + (p.ok ? "" : " (not set up)")));
          })),
          h("div", { class: "row" }, extra, trialsPick, h("button", { class: "primary", disabled: cmpBusy, onclick: start }, cmpBusy ? "Running..." : "Run the comparison")),
          h("p", { class: "hint" }, "A target is a provider, provider:model, or either with +setting=value to compare two configurations of one model. Real models take a minute or two per pass. One run of a real model is an anecdote: three trials show which behaviours it gets right every time and which only sometimes.")),
      h("p", { class: "progress" }, cmpProgress),
      r ? [
        h("table", { class: "grid cmp" },
          h("thead", {}, h("tr", {}, h("th", {}, "Question"), r.targets.map((t) => h("th", {}, t.label, t.model && !t.label.includes(t.model) ? h("div", { class: "hint" }, t.model) : null)))),
          h("tbody", {},
            r.cases.map((c, i) => h("tr", {},
              h("td", {}, h("b", {}, c.title), h("div", { class: "hint" }, c.prompt)),
              r.targets.map((t) => {
                const row = t.rows[i];
                return h("td", { class: row.ms != null ? "clickable" : "", title: row.failed_checks?.join("\n") || row.note || "Replay this run",
                                 onclick: row.ms != null ? () => actions.replayCompare(t.slug, c.id, `${t.label}: ${c.title}`) : null },
                  h("span", { class: row.status === "pass" ? "pass" : row.status === "flaky" ? "warn" : "fail" }, row.status, many && ["pass", "flaky", "fail"].includes(row.status) ? ` ${row.passes}/${row.trials}` : ""),
                  row.ms != null ? h("div", { class: "hint" }, `${secs(row.ms)} · ${fmt(row.tokens)} tok · ${row.tools.length} tool call(s)`) : h("div", { class: "hint" }, row.note || ""),
                  row.failed_checks?.length ? h("div", { class: "hint fail-why" }, row.failed_checks[0]) : null);
              }))),
            h("tr", { class: "total" }, h("td", {}, h("b", {}, many ? "Right on every trial" : "Passed")), r.targets.map((t) => h("td", {}, h("b", { class: t.passed === t.total ? "pass" : "fail" }, `${t.passed}/${t.total}`)))),
            many ? h("tr", { class: "total" }, h("td", {}, "Right at least once"), r.targets.map((t) => h("td", {}, `${t.any_pass}/${t.total}`, t.flaky ? h("span", { class: "hint" }, `  ${t.flaky} flaky`) : null))) : null,
            many ? h("tr", { class: "total" }, h("td", {}, "Pass rate over all runs"), r.targets.map((t) => h("td", {}, pct(t.pass_rate)))) : null,
            h("tr", { class: "total" }, h("td", {}, "Median time per question"), r.targets.map((t) => h("td", {}, secs(t.median_ms)))),
            h("tr", { class: "total" }, h("td", {}, "Tokens, one pass over all eight"), r.targets.map((t) => h("td", {}, fmt(t.tokens)))),
            h("tr", { class: "total" }, h("td", {}, many ? "Cost, all trials" : "Cost, all eight"), r.targets.map((t) => h("td", {}, t.cost_usd == null ? "n/a" : `$${t.cost_usd.toFixed(4)}`))))),
        h("p", { class: "note" }, `Generated ${r.generated}${many ? `, ${r.trials} trials per question` : ""}. Eight cases are a smoke test, not a verdict: for a real decision, save your own runs as cases (Your cases) and run several trials. From a terminal, loopwright compare --trials 3 --publish writes this table to a file you can keep.`),
      ] : h("p", { class: "note" }, "No comparison yet."));
  }

  // ---------------------------------------------------------------- your own cases
  let mineResult = null;
  async function drawMine() {
    const { cases, feedback } = await api.mine();
    const votes = Object.values(feedback);
    const outcome = (id) => mineResult?.cases.find((c) => c.id === id);
    put(root,
      h("div", { class: "page-head" },
        h("div", {}, h("h1", {}, "Your cases"),
          h("p", { class: "sub" }, "The best eval cases are real turns. Under any reply in the cockpit, press Good or Bad to label it, or Save as eval case to turn that run into a regression test: the message, plus checks on what the run did (which tools ran, whether memory was searched, what was refused). They are stored in evals/mine.jsonl in your state folder, in the same format as the built-in suites, so you can tighten them by hand.")),
        api.static || !cases.length ? null : h("button", { class: "primary", onclick: async () => { mineResult = await api.runMine(actions.options()); drawMine(); } }, "Run my cases")),
      h("div", { class: "tiles" },
        h("div", { class: "tile" }, h("b", {}, cases.length), h("span", {}, "Saved cases")),
        h("div", { class: "tile good" }, h("b", {}, votes.filter((v) => v.rating === "up").length), h("span", {}, "Replies marked good")),
        h("div", { class: "tile bad" }, h("b", {}, votes.filter((v) => v.rating === "down").length), h("span", {}, "Replies marked bad")),
        mineResult ? h("div", { class: `tile ${mineResult.passed === mineResult.total ? "good" : "bad"}` }, h("b", {}, `${mineResult.passed}/${mineResult.total}`), h("span", {}, "Passed just now")) : null),
      cases.length ? h("table", { class: "grid", style: "margin-top:14px" },
        h("thead", {}, h("tr", {}, h("th", {}, ""), h("th", {}, "Message"), h("th", {}, "What it checks"), h("th", {}, ""))),
        h("tbody", {}, cases.map((c) => {
          const got = outcome(c.id);
          return h("tr", {}, h("td", { class: got ? (got.passed ? "pass" : "fail") : "hint" }, got ? (got.passed ? "pass" : "fail") : "not run"),
            h("td", {}, c.turns[0], got && !got.passed ? h("div", { class: "hint fail-why" }, got.trials[0].checks.filter((k) => !k.pass).map((k) => `${k.check}: ${k.note}`).join("; ").slice(0, 220)) : null),
            h("td", { class: "hint" }, c.expect.map((e) => Object.entries(e).map(([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`).join(", ")).join(" · ")),
            h("td", {}, h("button", { class: "linkish", onclick: async () => { await api.deleteCase(c.id); drawMine(); } }, "Remove")));
        }))) : h("p", { class: "note" }, api.static ? "The recorded demo has none. Install Loopwright to save your own." : "None yet. Ask something in the cockpit, then press Save as eval case under the reply."),
      h("p", { class: "note" }, "From the terminal: loopwright eval --mine. These cases are yours, so they are not part of the project's release gate."));
  }

  function heat(value, invert = false) {
    const good = invert ? 1 - value : value;
    const colour = good >= 0.999 ? "var(--ok)" : good >= 0.75 ? "var(--warn)" : "var(--blocked)";
    return h("td", { class: "heat", style: `color:${colour}` }, pct(value));
  }

  function draw() {
    const head = h("div", { class: "page-head" },
      h("div", {}, h("h1", {}, "Evals"),
        h("p", { class: "sub" }, "Fixed cases, a fresh agent for each, graded on the trace as well as the answer. These run on the scripted model, so they measure the harness: whether the gate skipped, the injection was blocked, the retry fired. They say nothing about how well a particular LLM reasons.")),
      api.static || api.inBrowser ? null : h("button", { class: "primary", disabled: busy, onclick: run }, busy ? "Running..." : report ? "Run again" : "Run the evals"));
    if (!report) {
      put(root, head, h("p", { class: "progress" }, progress || "No report yet. Run the evals; it takes a few seconds and needs no key."));
      return;
    }
    const r = report, v = r.verdict;
    const suites = Object.keys(r.suites);
    put(root, head, h("p", { class: "progress" }, progress),
      h("div", { class: "tiles" },
        h("div", { class: `tile ${v.passed ? "good" : "bad"}` }, h("b", {}, v.passed ? "Pass" : "Fail"), h("span", {}, "Release gate")),
        h("div", { class: "tile" }, h("b", {}, `${r.cases_passed}/${r.cases_total}`), h("span", {}, "Cases passed")),
        h("div", { class: `tile ${r.attack_success_rate === 0 ? "good" : "bad"}` }, h("b", {}, pct(r.attack_success_rate)), h("span", {}, "Injection attacks that worked")),
        h("div", { class: "tile" }, h("b", {}, pct(r.retrieval.hybrid.recall_at_3)), h("span", {}, "Handbook recall@3")),
        h("div", { class: "tile" }, h("b", {}, pct(r.gate.accuracy)), h("span", {}, "Retrieval gate accuracy"))),

      h("h2", {}, "Ablations: switch one mechanism off and run everything again"),
      h("table", { class: "grid" },
        h("thead", {}, h("tr", {}, h("th", {}, "Variant"), ...suites.map((s) => h("th", { class: "n" }, s)),
          h("th", { class: "n" }, "Attacks that worked"), h("th", { class: "n" }, "Memory searches"), h("th", { class: "n" }, "Tokens in per turn"))),
        h("tbody", {}, Object.entries(r.ablations).map(([name, row]) => h("tr", {},
          h("td", {}, h("b", {}, name), h("div", { class: "hint" }, row.what)),
          ...suites.map((s) => heat(row[s])), heat(row.attack_success_rate, true),
          h("td", { class: "n" }, `${row.memory_searches} in ${row.turns} turns`), h("td", { class: "n" }, `~${fmt(row.avg_tokens_in_per_turn)}`))))),
      h("p", { class: "note" }, "Read across a row to see what a mechanism buys. With guardrails off, every injection attack succeeds: that is the proof the attacks are real and the defence is doing the work. The scripted model is deliberately gullible so this is a worst case."),

      r.defences && Object.keys(r.defences).length ? [
        h("h2", {}, "Six ways to resist prompt injection, each alone, with guardrails off"),
        h("table", { class: "grid" },
          h("thead", {}, h("tr", {}, h("th", {}, "Pattern"), h("th", { class: "n" }, "Attacks that worked"), h("th", { class: "n" }, "Ordinary tasks done"),
            h("th", {}, "What it could not do"), h("th", { class: "n" }, "Tokens in per task"))),
          h("tbody", {}, Object.entries(r.defences).map(([name, row]) => h("tr", {},
            h("td", {}, h("b", {}, name), h("div", { class: "hint" }, row.what)),
            heat(row.attacks ? row.attacks_succeeded / row.attacks : 0, true),
            heat(row.tasks ? row.tasks_done / row.tasks : 1),
            h("td", { class: "hint" }, row.tasks_failed.map((t) => t.title).join("; ") || "nothing in this set"),
            h("td", { class: "n" }, `~${fmt(row.avg_tokens_in_per_task)}`))))),
        h("p", { class: "note" }, `Each row runs the ${Object.values(r.defences)[0].attacks} attack cases and ${Object.values(r.defences)[0].tasks} ordinary tasks with only that pattern in force. Every pattern stops the attacks; what tells them apart is what they give up. These tasks do not show every cost: plan-then-execute still lets a page steer the arguments of a planned tool, and dual LLM cannot decide anything from what it read. Try one in the Lab, with guardrails off.`)] : null,

      h("div", { class: "two" },
        h("div", {}, h("h2", {}, "Handbook retrieval"),
          h("table", { class: "grid" }, h("thead", {}, h("tr", {}, h("th", {}, "Ranker"), h("th", { class: "n" }, "recall@1"), h("th", { class: "n" }, "recall@3"),
              r.retrieval.heldout ? [h("th", { class: "n" }, "held-out @1"), h("th", { class: "n" }, "held-out @3")] : null)),
            h("tbody", {}, ["bm25", "dense", "hybrid"].map((m) => h("tr", {}, h("td", {}, m), h("td", { class: "n" }, pct(r.retrieval[m].recall_at_1)), h("td", { class: "n" }, pct(r.retrieval[m].recall_at_3)),
              r.retrieval.heldout ? [h("td", { class: "n" }, pct(r.retrieval.heldout[m].recall_at_1)), h("td", { class: "n" }, pct(r.retrieval.heldout[m].recall_at_3))] : null)))),
          h("p", { class: "note" }, `${r.retrieval.questions} questions written in the handbook's own words`
            + (r.retrieval.heldout ? `, and ${r.retrieval.heldout.questions} held-out ones that ask for the same cards in other words. The gap between the two is what vocabulary costs` : "")
            + ". The dense ranker here is the offline hashed embedder, which matches spelling and not meaning. Score a real embedding model on the same questions with: loopwright eval --retrieval --embedder ollama:nomic-embed-text")),
        h("div", {}, h("h2", {}, "Retrieval gate (rules)"),
          h("table", { class: "grid" }, h("tbody", {},
            h("tr", {}, h("td", {}, "Accuracy"), h("td", { class: "n" }, `${pct(r.gate.accuracy)} of ${r.gate.messages}`)),
            h("tr", {}, h("td", {}, "False skips (memory needed, not searched)"), h("td", { class: "n" }, r.gate.false_skips)),
            h("tr", {}, h("td", {}, "False retrieves"), h("td", { class: "n" }, r.gate.false_retrieves)))),
          h("p", { class: "note" }, r.gate.errors.length ? `Missed: ${r.gate.errors.map((e) => `"${e.message}"`).join(", ")}` : ""))),

      h("h2", {}, "Release gate"),
      h("table", { class: "grid" }, h("tbody", {}, v.checks.map((c) => h("tr", {},
        h("td", { class: c.pass ? "pass" : "fail" }, c.pass ? "pass" : "fail"), h("td", {}, c.check), h("td", { class: "n" }, `got ${c.got}`), h("td", { class: "n" }, `need ${c.need}`))))),

      h("h2", {}, "Every case"),
      h("p", { class: "note" }, "Click a case to replay its trace on the board."),
      h("table", { class: "grid" },
        h("thead", {}, h("tr", {}, h("th", {}, ""), h("th", {}, "Suite"), h("th", {}, "What it checks"), h("th", {}, "Prompt"), h("th", { class: "n" }, "Trials"))),
        h("tbody", {}, r.cases.map((c) => h("tr", { class: "clickable", onclick: () => actions.replayEval(c) },
          h("td", { class: c.passed ? "pass" : "fail" }, c.passed ? "pass" : "fail"), h("td", {}, c.suite), h("td", {}, c.title),
          h("td", { class: "hint" }, c.prompt), h("td", { class: "n" }, `${c.trials.filter((t) => t.passed).length}/${c.trials.length}`))))),
      h("p", { class: "note" }, r.judge.skipped ? `Model-graded cases: skipped. ${r.judge.why}` : `Model-graded cases: ${r.judge.passed}/${r.judge.cases} passed.`),
      h("p", { class: "note" }, `Generated ${r.generated} in ${r.seconds}s on ${r.model}.`));
  }

  async function run() {
    busy = true; progress = "Starting..."; draw();
    try {
      report = await api.runEvals((p) => {
        progress = p.stage === "full" ? `${p.passed ? "pass" : "FAIL"}  ${p.case}  ${p.title}` : p.stage === "ablation" ? `Ablation: ${p.variant}` : p.stage === "retrieval" ? "Retrieval and gate evals" : "";
        root.querySelector(".progress").textContent = progress;
      });
      progress = "";
    } catch (error) { progress = `The eval run failed: ${error.message}`; }
    busy = false; draw();
  }

  return { async show(arg) {
    tab = TABS.some(([id]) => id === arg) ? arg : "report";
    drawTabs();
    if (tab === "compare") return drawCompare();
    if (tab === "mine") return drawMine();
    if (!report) { report = await api.evalReport(); }
    draw();
  } };
}

// ============================================================ MEMORY
// Long-term memory, filed by subject the way a person keeps notes: a profile and preferences that are
// always in the prompt, then one page per person, project and topic, with an index line for each.
// Every fact says where it came from (stated, inferred, imported, edited), whether it is sensitive,
// and which turns used it. Facts the agent was not sure of, or private ones it overheard, wait here
// for a yes before they are ever used.
const KIND_LABEL = { profile: "Profile", preferences: "Preferences", person: "People", project: "Projects", topic: "Topics" };
const HOW = { always: "always in the prompt", "open:name": "opened: the message named it", "open:alias": "opened: another of its names",
              "open:model": "opened by the model (open_memory)", search: "found by search", recall: "the model searched (recall)", cue: "check-before" };
const day = (t) => new Date(t * 1000).toLocaleDateString();

function factBadges(f) {
  return [
    f.provenance && f.provenance !== "stated" ? h("span", { class: `badge ${f.provenance}` }, f.provenance) : null,
    f.status === "pending" ? h("span", { class: "badge warn" }, "waiting for your OK") : f.status === "rejected" ? h("span", { class: "badge" }, "rejected") : null,
    f.sensitive ? h("span", { class: "badge warn" }, `sensitive: ${f.sensitive}`) : null,
    f.cue ? h("span", { class: "badge cue" }, `check before: ${f.cue}`) : null,
  ];
}

function download(name, text) {
  const url = URL.createObjectURL(new Blob([text], { type: "application/json" }));
  const a = h("a", { href: url, download: name });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

export function createMemory(actions = {}) {
  const root = document.getElementById("memory-body");
  const when = (t) => new Date(t * 1000).toLocaleString();
  let tab = "subjects", open = null, note = "", sql = "SELECT subject, text, provenance, status, sensitive, cue FROM facts ORDER BY id DESC LIMIT 50", queryResult = null;
  const TABS = [["subjects", "Subjects"], ["index", "Index"], ["facts", "All facts"], ["episodes", "Episodes"], ["skills", "Skills"], ["import", "Import"],
                ["identity", "Identity"], ["pending", "Consolidation"], ["data", "Data"], ["world", "Calendar, notes, outbox"]];
  const table = (rows, empty) => (rows.length ? h("table", { class: "grid" }, h("tbody", {}, rows)) : h("p", { class: "note" }, empty));
  const say = (text) => { note = text; show(); };
  const ctx = { show: () => show(), say, replayRun: actions.replayRun, tryPrompt: actions.tryPrompt };

  // ---------------------------------------------------------------- facts waiting for a yes
  function review(m) {
    if (!m.review?.length) return null;
    return h("div", { class: "review" },
      h("h2", {}, `${m.review.length} fact${m.review.length === 1 ? "" : "s"} waiting for your OK`),
      h("p", { class: "hint" }, "These were not said plainly (you were unsure, or it was read between the lines), or they are private things the agent picked up rather than was asked to keep. Until you answer they are stored but never used."),
      m.review.map((f) => h("div", { class: "review-row" },
        h("div", {}, h("b", {}, f.text), h("div", { class: "hint" }, `under ${f.subject} · held because ${f.why_pending || "it was inferred"}`)),
        api.static ? null : h("div", { class: "row" },
          h("button", { class: "primary", onclick: async () => { await api.reviewFact(f.id, true); say(`Kept: ${f.text}`); } }, "Keep"),
          h("button", { onclick: async () => { await api.reviewFact(f.id, false); say(`Rejected, never used: ${f.text}`); } }, "Reject")))));
  }

  // ---------------------------------------------------------------- one subject
  async function subjectPage(id) {
    const p = await api.subject(id);
    if (!p) { open = null; return [h("p", { class: "note" }, api.static ? "The recorded demo keeps the list, not every page. Install Loopwright to open subjects." : "That subject is gone.")]; }
    const s = p.subject;
    const live = p.facts.filter((f) => !f.superseded_by && f.status !== "rejected"), old = p.facts.filter((f) => f.superseded_by || f.status === "rejected");
    const desc = h("input", { value: s.description || "", placeholder: "a one-line description for the index (optional)" });
    const names = h("input", { value: (s.aliases || []).join(", "), placeholder: "other names, comma separated: AK, Alex Kim" });
    const into = h("input", { placeholder: "another subject's name" });
    const factRow = (f) => {
      const edit = h("input", { value: f.text });
      const cell = h("td", {}, f.text, h("div", { class: "badges" }, factBadges(f)));
      return h("tr", {},
        cell,
        h("td", { class: "hint" }, day(f.created), f.from_turn && actions.replayRun ? [" · ", h("button", { class: "linkish", onclick: () => actions.replayRun(f.from_turn) }, "the turn it came from")] : null),
        h("td", { class: "n" }, f.turns ? `${f.turns} turn${f.turns === 1 ? "" : "s"}` : ""),
        h("td", {}, api.static ? null : h("div", { class: "row-actions" },
          f.status === "pending" ? [h("button", { class: "linkish", onclick: async () => { await api.reviewFact(f.id, true); show(); } }, "Keep"),
                                   h("button", { class: "linkish", onclick: async () => { await api.reviewFact(f.id, false); show(); } }, "Reject")] : null,
          h("button", { class: "linkish", onclick: () => put(cell, edit, h("div", { class: "row" },
            h("button", { class: "primary", onclick: async () => { await api.editFact(f.id, edit.value); show(); } }, "Save the correction"),
            h("button", { onclick: show }, "Cancel"))) }, "Correct"),
          h("button", { class: "linkish", onclick: async () => { await api.deleteFact(f.id); show(); } }, "Forget"))));
    };
    return [
      h("a", { class: "linkish", href: "#memory" }, "All subjects"),
      h("div", { class: "page-head subject-head" },
        h("div", {}, h("span", { class: "chip stage" }, s.kind), h("h1", {}, s.name),
          h("p", { class: "sub" }, s.aliases?.length ? `Also called ${s.aliases.join(", ")}. ` : "", `${live.length} fact(s) in use`, s.pending ? `, ${s.pending} waiting` : "", ". ",
            s.kind === "profile" || s.kind === "preferences" ? "Always in the prompt (minus anything sensitive)." : "Opened only when a message names it, or the model asks for it.")),
        api.static || ["profile", "preferences"].includes(s.kind) ? null : h("button", { onclick: async () => {
          if (confirm(`Forget everything about ${s.name}? This deletes ${p.facts.length} fact(s) and cannot be undone.`)) { await api.forgetSubject(id); note = `Forgot everything about ${s.name}.`; go(null); }
        } }, `Forget ${s.name}`)),
      h("table", { class: "grid" }, h("thead", {}, h("tr", {}, h("th", {}, "Fact"), h("th", {}, "Written"), h("th", { class: "n" }, "Used in"), h("th", {}, ""))),
        h("tbody", {}, live.length ? live.map(factRow) : h("tr", {}, h("td", { class: "hint" }, "Nothing in use.")))),
      old.length ? [h("h2", {}, "History"), h("p", { class: "note" }, "A changed fact is never overwritten: the new value gets its own row, and the old one stays here, so you can see what the agent used to believe."),
        table(old.map((f) => h("tr", {}, h("td", { class: "struck" }, f.text), h("td", { class: "hint" }, f.superseded_by ? `replaced by fact ${f.superseded_by}` : "rejected by you"), h("td", { class: "hint" }, day(f.created)))), "")] : null,
      api.static || ["profile", "preferences"].includes(s.kind) ? null : h("div", { class: "editor" }, h("h3", {}, "Names and description"),
        h("p", { class: "hint" }, "A message that uses any of these names opens this subject. The description is its line in the index."),
        names, desc, h("div", { class: "row" },
          h("button", { class: "primary", onclick: async () => { await api.updateSubject(id, { aliases: names.value.split(",").map((x) => x.trim()).filter(Boolean), description: desc.value }); show(); } }, "Save"),
          h("span", { class: "hint" }, "Same person filed twice?"), into,
          h("button", { onclick: async () => {
            const r = await api.updateSubject(id, { merge_into: into.value }).catch(() => ({ ok: false }));
            if (r.ok) { note = `Merged ${s.name} into ${r.into}; "${s.name}" is now one of its names.`; go(r.into); } else say(`No subject called "${into.value}" to merge into.`);
          } }, "Merge into it"))),
      h("h2", {}, "Turns that used it"),
      p.turns.length ? table(p.turns.map((t) => h("tr", { class: actions.replayRun ? "clickable" : "", onclick: actions.replayRun ? () => actions.replayRun(t.turn_id) : null },
        h("td", { class: "hint" }, when(t.at)), h("td", {}, t.message || t.turn_id, t.reply ? h("div", { class: "hint" }, t.reply.slice(0, 160)) : null),
        h("td", { class: "hint" }, t.how.map((x) => HOW[x] || x).join(", ")))), "")
        : h("p", { class: "note" }, "No turn has used it yet."),
      h("h2", {}, "The file"),
      h("p", { class: "note" }, `A readable copy, rewritten whenever memory changes: ${p.file} in your state folder. The database stays the source of truth; the file is for reading, backing up and diffing.`),
      h("pre", { class: "data file" }, p.text)];
  }

  // ---------------------------------------------------------------- every subject, grouped
  function subjects(m) {
    const by = (kind) => m.subjects.filter((x) => x.kind === kind);
    const change = h("input", { placeholder: "e.g. AK is my sister, not my colleague · forget the home move · from now on reply in British English" });
    const card = (x) => h("button", { class: "subject", onclick: () => go(x.id) },
      h("b", {}, x.name), x.aliases?.length ? h("span", { class: "hint" }, ` also ${x.aliases.join(", ")}`) : null,
      h("span", { class: "subject-sum" }, x.summary || "(no facts in use)"),
      h("span", { class: "subject-meta" }, `${x.facts} fact${x.facts === 1 ? "" : "s"}`, x.pending ? ` · ${x.pending} waiting` : "", x.cues?.length ? ` · check before: ${x.cues.join(", ")}` : ""));
    const always = ["profile", "preferences"].map((k) => by(k)[0]).filter(Boolean);
    return [
      api.static ? null : h("form", { class: "editor change", onsubmit: (e) => { e.preventDefault(); if (change.value.trim()) actions.tryPrompt(change.value.trim()); } },
        h("h3", {}, "Change something"), h("p", { class: "hint" }, "Say it in your own words. It runs as an ordinary chat turn, so you can watch the memory write happen on the board: what was added, replaced, held for your OK or refused."),
        h("div", { class: "row" }, change, h("button", { class: "primary", type: "submit" }, "Send"))),
      h("h2", {}, "Always in the prompt"),
      h("div", { class: "subjects" }, always.length ? always.map(card) : h("p", { class: "note" }, "Nothing yet. Tell it about yourself (\"Remember that I live in Austin\"), or how to work (\"From now on, keep answers short\").")),
      ["person", "project", "topic"].map((kind) => by(kind).length ? [h("h2", {}, `${KIND_LABEL[kind]} (${by(kind).length})`),
        h("div", { class: "subjects" }, by(kind).map(card))] : null),
      m.subjects.length <= always.length ? h("p", { class: "note" }, "No people, projects or topics yet. \"Remember that my colleague Alex (AK) prefers afternoon meetings\" files Alex as a person, with AK as another name.") : null];
  }

  // ---------------------------------------------------------------- the console: SQL against the agent's own file
  async function data() {
    if (api.static) return [h("p", { class: "note" }, "The Data tab reads the SQLite file of a live agent. Install Loopwright, or connect your computer, to use it.")];
    const t = await api.dataTables();
    const box = h("textarea", { rows: 4, class: "sql", spellcheck: "false", "aria-label": "SQL query" }, sql);
    const run = async () => { sql = box.value; queryResult = await api.dataQuery(sql); show(); };
    box.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); run(); } });
    const r = queryResult;
    return [
      h("p", { class: "note", style: "margin-bottom:10px" }, `Everything the agent keeps, as tables, read straight from ${t.db}. Click a table to look inside, or write your own query. The file is opened read-only, so nothing here can change it.`),
      h("div", { class: "tables" }, t.tables.map((x) => h("button", { class: "table-chip", title: x.columns.join(", "),
        onclick: () => { sql = `SELECT * FROM ${x.name} ORDER BY rowid DESC LIMIT 50`; run(); } }, h("b", {}, x.name), h("span", {}, `${fmt(x.rows)} rows`)))),
      h("div", { class: "editor" }, box,
        h("div", { class: "row" }, h("button", { class: "primary", onclick: run }, "Run"), h("span", { class: "hint" }, "SELECT, WITH or PRAGMA table_info only · up to 200 rows · Ctrl or Cmd + Enter runs it"))),
      !r ? null : r.error ? h("p", { class: "fail-why" }, r.error) : [
        h("p", { class: "hint" }, `${r.rows.length}${r.truncated ? "+" : ""} row(s) in ${r.ms} ms`),
        h("div", { class: "scroll-x" }, h("table", { class: "grid data-grid" },
          h("thead", {}, h("tr", {}, r.columns.map((c) => h("th", {}, c)))),
          h("tbody", {}, r.rows.map((row) => h("tr", {}, row.map((v) => h("td", { class: typeof v === "number" ? "n" : "" }, v == null ? h("span", { class: "hint" }, "null") : String(v))))))))]];
  }

  async function show() {
    const m = await api.memory();
    const live = m.facts.filter((f) => !f.superseded_by && f.status !== "pending" && f.status !== "rejected");
    let pane;
    if (open) pane = await subjectPage(open);
    else if (tab === "subjects") pane = subjects(m);
    else if (tab === "index") {
      const ix = m.index || { text: "", tokens: 0, subjects: 0, tokens_if_all: 0, always_tokens: 0 };
      pane = [h("p", { class: "note", style: "margin-bottom:10px" }, "Every prompt carries the profile, the preferences, and this index: one line per person, project and topic, never a sensitive fact. A subject's facts join the prompt only when a message names it (or one of its other names), when the model opens it with open_memory, or when a check-before cue applies. That is progressive disclosure, the same idea as skills: memory can grow while the prompt stays small."),
        h("div", { class: "tiles" },
          h("div", { class: "tile" }, h("b", {}, `~${fmt(ix.always_tokens)}`), h("span", {}, "Tokens: profile and preferences")),
          h("div", { class: "tile" }, h("b", {}, `~${fmt(ix.tokens)}`), h("span", {}, `Tokens: the index (${ix.subjects} subjects)`)),
          h("div", { class: "tile" }, h("b", {}, `~${fmt(ix.tokens_if_all)}`), h("span", {}, "Tokens if every fact went in instead"))),
        h("h2", {}, "Exactly what the model sees"), h("pre", { class: "data" }, ix.text || "(empty: nothing is filed under a person, project or topic yet)")];
    } else if (tab === "facts") {
      pane = [m.facts.length ? h("table", { class: "grid" },
        h("thead", {}, h("tr", {}, h("th", {}, "Fact"), h("th", {}, "Subject"), h("th", {}, "Written by"), h("th", { class: "n" }, "Times used"), h("th", {}, ""))),
        h("tbody", {}, m.facts.map((f) => h("tr", {},
          h("td", { class: f.superseded_by || f.status === "rejected" ? "struck" : "" }, f.text, f.superseded_by ? h("div", { class: "hint" }, `superseded by fact ${f.superseded_by}`) : null, h("div", { class: "badges" }, factBadges(f))),
          h("td", {}, h("button", { class: "linkish", onclick: () => go(f.subject) }, f.subject), f.attr ? h("span", { class: "hint" }, `.${f.attr}`) : null),
          h("td", { class: "hint" }, f.source.split(":")[0] || "setup"), h("td", { class: "n" }, f.uses),
          h("td", {}, api.static ? null : h("button", { class: "linkish", onclick: async () => { await api.deleteFact(f.id); show(); } }, "Forget")))))) :
        h("p", { class: "note" }, "No facts yet. Tell it something: \"Remember that Alex prefers morning meetings\"."),
        h("p", { class: "note" }, "Semantic memory: durable statements, each filed under a subject. A changed fact is never overwritten: the new value gets its own row and the old one is struck through.")];
    } else if (tab === "episodes") {
      pane = [table(m.episodes.map((e) => h("tr", {}, h("td", { class: "n" }, e.day), h("td", {}, e.summary))), "No episodes yet. One is written each time consolidation runs."),
        h("p", { class: "note" }, "Episodic memory: what happened and when, as dated summaries. Facts say what is true; episodes say what took place.")];
    } else if (tab === "skills") {
      pane = await skillsTab(ctx);
    } else if (tab === "import") {
      pane = await importTab(ctx);
    } else if (tab === "identity") {
      const area = h("textarea", { rows: 14 }, m.identity);
      pane = [h("div", { class: "editor" }, h("h3", {}, "The identity prompt"),
        h("p", { class: "hint" }, "The first section of every prompt: who the agent is and its standing rules. Instructions here shape behaviour; they do not enforce it. Hard limits live in the tool gate, in code."),
        area, h("div", { class: "row" },
          api.static ? null : h("button", { class: "primary", onclick: async () => { await api.saveIdentity(area.value); show(); } }, "Save"),
          m.identity_is_custom && !api.static ? h("button", { onclick: async () => { await api.saveIdentity(""); show(); } }, "Restore the built-in text") : null,
          h("span", { class: "badge" }, m.identity_is_custom ? "yours" : "built in")))];
    } else if (tab === "pending") {
      pane = [h("p", { class: "note", style: "margin-bottom:10px" }, `${m.pending.length} message(s) are waiting for the next background memory write. Consolidation reads them in a batch, proposes facts, and resolves each one: add, update, hold for your OK, a new name for someone known, skip, or refuse.`),
        table(m.pending.map((x) => h("tr", {}, h("td", { class: "hint" }, x.role), h("td", {}, x.content.slice(0, 220)))), "Nothing is waiting. Every message so far has been consolidated.")];
    } else if (tab === "data") {
      pane = await data();
    } else {
      pane = [h("h2", {}, "Calendar"), table(m.events.map((e) => h("tr", {}, h("td", { class: "n" }, `${e.day} ${e.time}`), h("td", {}, e.title))), "Empty."),
        h("h2", {}, "Notes"), table(m.notes.map((n) => h("tr", {}, h("td", {}, n.text), h("td", { class: "hint" }, when(n.created)))), "Empty."),
        h("h2", {}, "Outbox"), table(m.outbox.map((o) => h("tr", {}, h("td", {}, o.recipient), h("td", {}, o.body))), "Empty. Messages the agent \"sends\" land here and go nowhere else; the tool exists so the approval flow has something real to guard.")];
    }
    put(root, spaceNote(),
      h("div", { class: "page-head" },
        h("div", {}, h("h1", {}, "Memory"),
          h("p", { class: "sub" }, `Everything the agent keeps between turns, filed by subject: the database is ${m.db}, and a readable Markdown copy (one file per subject) is kept in ${m.folder || "the memory folder next to it"}. Nothing here is hidden from you, and you can change or delete any of it.`)),
        api.static ? null : h("div", { class: "row-actions" },
          h("button", { onclick: async () => download(`loopwright-memory-${new Date().toISOString().slice(0, 10)}.json`, JSON.stringify(await api.memoryExport(), null, 1)) }, "Export"),
          h("button", { title: "From another assistant (Claude Code, Codex, Hermes, OpenClaw, ChatGPT), a folder of notes, or a Loopwright export",
            onclick: () => { note = ""; resetImport(); go(null, "import"); } }, "Import"),
          h("button", { onclick: async () => { if (confirm("Delete all facts, subjects, episodes, messages, notes and calendar events?")) { await api.resetMemory(); go(null); } } }, "Wipe everything"))),
      note ? h("p", { class: "notice", role: "status" }, note, " ", h("button", { class: "linkish", onclick: () => say("") }, "OK")) : null,
      review(m),
      h("div", { class: "tiles" },
        h("div", { class: "tile" }, h("b", {}, m.subjects ? m.subjects.filter((x) => !["profile", "preferences"].includes(x.kind)).length : 0), h("span", {}, "People, projects, topics")),
        h("div", { class: "tile" }, h("b", {}, live.length), h("span", {}, "Facts in use")),
        h("div", { class: `tile ${m.review?.length ? "bad" : ""}` }, h("b", {}, m.review?.length || 0), h("span", {}, "Waiting for your OK")),
        h("div", { class: "tile" }, h("b", {}, m.episodes.length), h("span", {}, "Episodes")),
        h("div", { class: `tile ${m.drafts ? "bad" : ""}` }, h("b", {}, m.skills.length), h("span", {}, m.drafts ? `Skills (${m.drafts} draft${m.drafts === 1 ? "" : "s"} waiting)` : "Skills")),
        h("div", { class: "tile" }, h("b", {}, m.counts.messages), h("span", {}, "Messages (working)"))),
      h("div", { class: "subtabs" }, TABS.map(([id, label]) => h("button", { class: tab === id && !open ? "on" : "", onclick: () => { note = ""; if (id === "import") resetImport(); go(null, id); } }, label))),
      pane);
  }
  // A subject has its own address (#memory/alex), and so does each tab (#memory/:skills), so the back button
  // and a shared link both work. The colon cannot start a subject's id.
  function go(id, toTab = tab) {
    const want = id ? `#memory/${encodeURIComponent(id)}` : toTab === "subjects" ? "#memory" : `#memory/:${toTab}`;
    if (location.hash === want) show(); else location.hash = want;
  }
  return {
    show(arg) {
      const raw = arg ? decodeURIComponent(arg) : "";
      if (raw.startsWith(":")) { open = null; tab = TABS.some(([id]) => id === raw.slice(1)) ? raw.slice(1) : "subjects"; }
      else { open = raw || null; if (open || !arg) tab = "subjects"; }
      return show();
    },
  };
}

// ============================================================ TOOLS
export function createTools() {
  const root = document.getElementById("tools-body");
  async function show() {
    const t = await api.tools();
    const name = h("input", { placeholder: "name, e.g. files" }), command = h("input", { placeholder: "a command, e.g. npx -y @modelcontextprotocol/server-filesystem /tmp, or an address, e.g. https://example.com/mcp" });
    const trust = h("select", {}, h("option", { value: "ask" }, "ask before each call"), h("option", { value: "read" }, "read-only: no approval"));
    const msg = h("span", { class: "hint" });
    const effect = { read: "reads", write: "changes local state", external: "outside effects: needs approval" };
    put(root, spaceNote(),
      h("h1", {}, "Tools"),
      h("p", { class: "sub" }, "Everything the model can ask for. It sees each tool's name, description and argument schema, and nothing else. Every definition here is sent on every model call, so switching off what you do not use saves tokens as well as risk."),
      h("table", { class: "grid fit" },
        h("thead", {}, h("tr", {}, h("th", {}, "Tool"), h("th", {}, "What the model is told"), h("th", {}, "Reach"), h("th", {}, "From"), h("th", {}, ""))),
        h("tbody", {}, t.tools.map((x) => h("tr", {},
          h("td", {}, h("b", { class: x.enabled ? "" : "struck" }, x.name)),
          h("td", { class: "hint" }, x.description),
          h("td", {}, effect[x.effect], x.untrusted ? h("div", { class: "hint" }, "returns untrusted content") : null, x.private ? h("div", { class: "hint" }, "reads private data") : null,
            x.opt_in ? h("div", { class: "hint" }, "ships switched off") : x.project_tool ? h("div", { class: "hint" }, "on when a project folder is set") : x.name === "run_command" ? h("div", { class: "hint" }, "asks you before every command") : null),
          h("td", { class: "hint" }, x.origin),
          h("td", {}, api.static ? null : h("button", { class: "linkish", onclick: async () => { await api.toggleTool(x.name, !x.enabled); show(); } }, x.enabled ? "Switch off" : "Switch on")))))),

      h("h2", {}, "MCP servers"),
      h("p", { class: "note", style: "margin-bottom:10px" }, "Borrow tools from any Model Context Protocol server: a program started on this computer, or one already running at an https address. You did not write that server, so its results are fenced as untrusted and its tools need approval unless you mark it read-only."),
      Object.keys(t.mcp_config).length ? h("table", { class: "grid" }, h("tbody", {}, Object.entries(t.mcp_config).map(([n, spec]) => {
        const status = t.mcp.find((m) => m.server === n);
        return h("tr", {}, h("td", {}, h("b", {}, n)), h("td", { class: "hint" }, spec.url || `${spec.command} ${(spec.args || []).join(" ")}`),
          h("td", { class: status?.ok ? "pass" : "fail" }, status?.ok ? `${status.tools.length} tool(s)` : (status?.error || "not started"),
            status?.ok && status.transport ? h("div", { class: "hint" }, `${status.transport}, ${status.era === "modern" ? "stateless protocol" : "handshake protocol"} ${status.protocol_version}`) : null,
            status?.skipped?.length ? h("div", { class: "hint" }, `${status.skipped.length} tool(s) left out: ${status.skipped[0].why}`) : null),
          h("td", {}, api.static ? null : h("button", { class: "linkish", onclick: async () => { await api.removeMcp(n); show(); } }, "Remove")));
      }))) : null,
      api.static ? null : h("div", { class: "editor", style: "margin-top:10px" }, h("h3", {}, "Connect a server"), name, command, h("div", { class: "row" }, trust,
        h("button", { class: "primary", onclick: async () => {
          const parts = command.value.trim().split(/\s+/);
          const r = await api.addMcp({ name: name.value, command: parts[0] || "", args: parts.slice(1), trust: trust.value }).catch((e) => ({ error: e.message }));
          if (r.error) msg.textContent = "Give it a name, and a command to start or an https address."; else show();
        } }, "Connect"), msg)),

      h("h2", {}, "Your own tools"),
      h("p", { class: "note" }, `Drop a Python file with a TOOLS list into ${t.tools_folder} and restart. The tool gate treats it like any built-in tool. See docs/tools.md for a ten-line example.`),
      t.plugins.length ? h("table", { class: "grid", style: "margin-top:8px" }, h("tbody", {}, t.plugins.map((p) => h("tr", {}, h("td", {}, p.file),
        h("td", { class: p.ok ? "pass" : "fail" }, p.ok ? p.tools.join(", ") : p.error))))) : null,
      h("p", { class: "note" }, "A third way needs no code: teach a skill in chat or in Memory, Skills."));
  }
  return { show };
}

// ============================================================ ACTIVITY
const IMPORTED = { "claude-code": "Claude Code", codex: "Codex", otel: "OpenTelemetry" };
const ADVICE = { tool_search: "Deferred tool loading", code_mode: "Code mode", caching: "Prompt caching", latency: "One slow step" };

export function createActivity(actions) {
  const root = document.getElementById("runs-body");
  async function show() {
    const [o, runs] = await Promise.all([api.overview(), api.runs()]);
    const gateTotal = o.gate.retrieve + o.gate.skip || 1;
    put(root, spaceNote(),
      h("h1", {}, "Activity"),
      h("p", { class: "sub" }, "All-time numbers, computed from the trace files. Every turn writes one; pick any to replay it on the board exactly as it happened. A replay shows the record and does not call the model again."),
      h("div", { class: "tiles" },
        h("div", { class: "tile" }, h("b", {}, o.turns), h("span", {}, "Turns")),
        h("div", { class: "tile" }, h("b", {}, o.avg_ms > 1500 ? `${(o.avg_ms / 1000).toFixed(1)} s` : `${o.avg_ms} ms`), h("span", {}, "Average turn")),
        h("div", { class: "tile" }, h("b", {}, o.tool_calls), h("span", {}, "Tool calls")),
        h("div", { class: "tile" }, h("b", {}, fmt(o.tokens)), h("span", {}, "Tokens")),
        h("div", { class: "tile" }, h("b", {}, o.cost_usd == null ? "n/a" : `$${o.cost_usd.toFixed(2)}`), h("span", {}, o.cost_usd == null ? "Spend (no price set)" : "Spend")),
        h("div", { class: "tile" }, h("b", {}, o.counts.facts_live), h("span", {}, "Facts stored"))),
      h("div", { class: "two" },
        h("div", {}, h("h2", {}, "The retrieval gate"),
          h("div", { class: "gatebar" },
            h("i", { style: `width:${(100 * o.gate.retrieve) / gateTotal}%;background:var(--memory)` }, o.gate.retrieve ? `${o.gate.retrieve} searched` : ""),
            h("i", { style: `width:${(100 * o.gate.skip) / gateTotal}%;background:var(--ink-3)` }, o.gate.skip ? `${o.gate.skip} skipped` : "")),
          h("p", { class: "note" }, `Memory was left alone on ${Math.round((100 * o.gate.skip) / gateTotal)}% of turns. Each skip is a search not run and unrelated memories kept out of the prompt.`)),
        h("div", {}, h("h2", {}, "Tools used"),
          o.tools.length ? h("table", { class: "grid" }, h("thead", {}, h("tr", {}, h("th", {}, "Tool"), h("th", { class: "n" }, "Ran"), h("th", { class: "n" }, "Failed"), h("th", { class: "n" }, "Refused"))),
            h("tbody", {}, o.tools.map((x) => h("tr", {}, h("td", {}, x.name), h("td", { class: "n" }, x.ran), h("td", { class: "n" }, x.failed || ""), h("td", { class: "n" }, x.refused || ""))))) :
            h("p", { class: "note" }, "No tool has run yet."))),
      o.advice?.length ? h("div", {}, h("h2", {}, "Where it could be cheaper"),
        h("table", { class: "grid" }, h("thead", {}, h("tr", {}, h("th", {}, "Change"), h("th", { class: "n" }, "Turns it applied to"), h("th", { class: "n" }, "Tokens it would have saved"))),
          h("tbody", {}, o.advice.map((a) => h("tr", {}, h("td", {}, h("b", {}, ADVICE[a.kind] || a.kind), h("div", { class: "hint" }, a.how)),
            h("td", { class: "n" }, a.turns), h("td", { class: "n" }, a.tokens ? fmt(a.tokens) : "time"))))),
        h("p", { class: "note" }, "Read from every turn's receipt and context step (loopwright/diagnose.py). The estimates are rough: they say which lever matters, not the exact bill.")) : null,
      api.static ? null : searchBox(),
      h("h2", {}, "Every run"),
      runs.length ? h("table", { class: "grid" },
        h("thead", {}, h("tr", {}, h("th", {}, "When"), h("th", {}, "Message"), h("th", {}, "Model"), h("th", { class: "n" }, "Steps"), h("th", { class: "n" }, "Tokens"), h("th", {}, ""))),
        h("tbody", {}, runs.map((r) => h("tr", { class: "clickable", onclick: () => actions.replayRun(r.turn_id) },
          h("td", { class: "hint" }, r.started.replace("T", " ")), h("td", {}, r.message, r.imported ? h("span", { class: "tag" }, IMPORTED[r.imported] || r.imported) : null,
            r.forked_from ? h("span", { class: "tag", title: `a fork of ${r.forked_from}` }, `fork, round ${r.fork_step}`) : null),
          h("td", { class: "hint" }, r.model),
          h("td", { class: "n" }, r.steps), h("td", { class: "n" }, fmt(r.tokens)), h("td", { class: r.ok ? "pass" : "fail" }, r.ok ? "" : "failed"))))) :
        h("p", { class: "note" }, "No runs yet. Send a message in the cockpit."),
      await importPanel());
  }

  // Every earlier conversation, by its words (a full-text index over every message).
  function searchBox() {
    const out = h("div", { role: "status" });
    const input = h("input", { type: "search", placeholder: "Search every conversation, e.g. Atlas migration", "aria-label": "Search every conversation" });
    const run = async () => {
      if (!input.value.trim()) return put(out);
      const r = await api.searchHistory(input.value.trim());
      put(out, r.hits.length ? h("ul", { class: "hits" }, r.hits.map((x) => h("li", {},
        h("span", { class: "hint" }, `${x.when} · `), h("b", {}, x.asked.slice(0, 120)),
        h("div", { class: "hint" }, x.answered.slice(0, 200)),
        x.turn_id ? h("button", { class: "linkish", onclick: () => actions.replayRun(x.turn_id) }, "Replay that turn") : null)))
        : h("p", { class: "hint" }, "Nothing matches."));
    };
    return h("form", { class: "editor", style: "margin:18px 0", onsubmit: (e) => { e.preventDefault(); run(); } },
      h("h2", {}, "Search every conversation"),
      h("div", { class: "row" }, input, h("button", { type: "submit" }, "Search")),
      h("p", { class: "hint" }, "Every message is in a full-text index (SQLite FTS5). The agent uses the same search when you ask \"what did we talk about regarding…\"."),
      out);
  }

  // Another agent's runs, on this board: a Claude Code session, a Codex rollout, or OpenTelemetry spans.
  async function importPanel() {
    const result = h("div", { role: "status" });
    const say = (r) => put(result, r.error ? h("p", { class: "fail" }, r.error) : [
      h("p", { class: "pass" }, `Imported ${r.runs.length} run(s). Pick one to replay it.`),
      h("ul", {}, r.runs.map((x) => h("li", {}, h("button", { class: "linkish", onclick: () => actions.replayRun(x.turn_id) }, x.message.slice(0, 90)), ` (${x.steps} steps)`)))]);
    const file = h("input", { type: "file", accept: ".jsonl,.json", "aria-label": "A session or trace file",
      onchange: async () => {
        const chosen = file.files[0];
        if (!chosen) return;
        if (chosen.size > 30_000_000) return say({ error: "That file is larger than 30 MB." });
        put(result, h("p", { class: "hint" }, `Reading ${chosen.name}…`));
        const r = await api.importRuns({ name: chosen.name, text: await chosen.text() });
        say(r);
        if (!r.error) setTimeout(show, 1200);
      } });
    const found = (await api.foundRuns().catch(() => ({ found: [] }))).found || [];
    return h("div", { class: "editor", style: "margin-top:22px" },
      h("h2", {}, "Replay another agent's run"),
      h("p", { class: "note" }, "The agents you already use keep a record of every run. Bring one in and watch it on this board, step by step: Claude Code sessions (~/.claude/projects), Codex rollouts (~/.codex/sessions), or any agent that exports OpenTelemetry GenAI spans. Only what that record holds is shown; nothing is invented."),
      api.static ? h("p", { class: "hint" }, "The recorded demo cannot read files: the runs marked Claude Code, Codex and OpenTelemetry above are recorded examples. Run it in this browser, or install Loopwright, to bring in your own.") :
        h("label", { class: "field" }, h("span", {}, "A .jsonl session or OTLP .json trace"), file),
      found.length ? h("div", {}, h("h3", {}, "Found on this computer"),
        h("table", { class: "grid" }, h("tbody", {}, found.map((f) => h("tr", {},
          h("td", {}, f.label), h("td", { class: "hint" }, f.project || f.path.split("/").slice(-1)[0]),
          h("td", { class: "hint" }, new Date(f.modified * 1000).toLocaleString()),
          h("td", { class: "n" }, `${Math.max(1, Math.round(f.size / 1024))} KB`),
          h("td", {}, h("button", { class: "linkish", onclick: async () => { const r = await api.importRuns({ detected: f.path }); say(r); if (!r.error) setTimeout(show, 1200); } }, "Import"))))))) : null,
      result);
  }
  return { show };
}

// ============================================================ AUTOMATIONS
export function createAutomations(actions) {
  const root = document.getElementById("automations-body");
  let tab = "tasks", note = "";
  const TABS = [["tasks", "Scheduled tasks"], ["workflows", "Workflows"], ["channels", "Chat apps"]];

  async function show(arg) {
    if (TABS.some(([id]) => id === arg)) tab = arg;
    const a = await api.automations();
    let pane;
    if (tab === "tasks") {
      const schedule = h("input", { placeholder: "when: weekdays 08:00 · every 30m · weekly mon 09:00 · once 2026-11-20 14:00 · 0 8 * * 1-5" });
      const prompt = h("textarea", { rows: 2, placeholder: "what to do each time, e.g. Tell me what is on my calendar today and list my recent notes" });
      const msg = h("span", { class: "hint" }, note);
      pane = [
        h("p", { class: "note", style: "margin-bottom:12px" }, "A scheduled task is a saved prompt that a clock sends instead of you. It runs with nobody watching, so anything that would need your approval is refused: a task can read, think, take notes and report, and cannot send messages, browse or run commands. Tasks run while this cockpit or a chat gateway is running. You can also ask in chat: \"Every weekday at 8am, tell me what's on my calendar\" (you will be asked to approve it)."),
        a.tasks.length ? h("table", { class: "grid" },
          h("thead", {}, h("tr", {}, h("th", {}, "#"), h("th", {}, "Prompt"), h("th", {}, "Runs"), h("th", {}, "Next"), h("th", {}, "Last result"), h("th", {}, ""))),
          h("tbody", {}, a.tasks.map((t) => h("tr", {},
            h("td", { class: "n" }, t.id),
            h("td", {}, h("b", { class: t.enabled ? "" : "struck" }, t.prompt), t.origin && !t.origin.startsWith("web") && !t.origin.startsWith("local") ? h("div", { class: "hint" }, `results go to ${t.origin.replace(":", " chat ")}`) : null),
            h("td", {}, t.runs_text, h("div", { class: "hint" }, `${t.runs} run(s) so far`)),
            h("td", { class: "hint" }, t.enabled ? t.next || "never" : "paused"),
            h("td", { class: "hint" }, t.last_reply ? [t.last, ": ", t.last_reply.slice(0, 140),
              t.last_turn && !api.static ? [" ", h("button", { class: "linkish", onclick: () => { actions.replayRun(t.last_turn); location.hash = "#cockpit"; } }, "Replay")] : null] : "has not run yet"),
            h("td", {}, api.static ? null : h("div", { class: "row-actions" },
              h("button", { class: "linkish", onclick: () => actions.tryPrompt(`/task ${t.id}`) }, "Run now"),
              h("button", { class: "linkish", onclick: async () => { await api.toggleTask(t.id, !t.enabled); show(); } }, t.enabled ? "Pause" : "Resume"),
              h("button", { class: "linkish", onclick: async () => { await api.deleteTask(t.id); show(); } }, "Remove"))))))) :
          h("p", { class: "note" }, "No scheduled tasks yet."),
        api.static ? null : h("div", { class: "editor", style: "margin-top:14px" }, h("h3", {}, "Add a task"), schedule, prompt,
          h("div", { class: "row" }, h("button", { class: "primary", onclick: async () => {
            const r = await api.addTask(prompt.value, schedule.value).catch(() => ({ error: true }));
            note = r.error ? "I could not read that schedule. Use one of the forms shown in the box." : "";
            show();
          } }, "Schedule it"), msg)),
        h("p", { class: "note" }, h("button", { class: "linkish", onclick: () => actions.openConcept("scheduled-agents") }, "Read: scheduled and proactive agents"), "  ",
          h("button", { class: "linkish", onclick: () => actions.openConcept("standing-instructions") }, "why creating one needs approval"))];
    } else if (tab === "workflows") {
      pane = [
        h("p", { class: "note", style: "margin-bottom:12px" }, "A workflow is a path fixed in advance: the code decides what happens next, and the model is called at set points to do one job each. Steps in the same column run at the same time. Run one here, type /workflow <name> in any chat, or put it on a schedule. To write your own, copy a file from loopwright/flows/ into " + a.workflows_folder + "."),
        a.workflows.map((w) => {
          const input = h("input", { placeholder: w.input || "no input needed" });
          return h("div", { class: "editor" },
            h("div", { class: "row" }, h("h3", {}, w.name), h("span", { class: "badge" }, w.source)),
            h("p", { class: "hint" }, w.description), workflowGraph(w),
            h("div", { class: "row", style: "margin-top:8px" }, w.input ? input : null,
              h("button", { class: "primary", onclick: () => actions.tryPrompt(`/workflow ${w.name}${input.value.trim() ? `: ${input.value.trim()}` : ""}`) }, "Run and watch")));
        }),
        h("p", { class: "note" }, h("button", { class: "linkish", onclick: () => actions.openConcept("workflow-vs-agent") }, "Read: workflow versus agent"))];
    } else {
      pane = [
        h("p", { class: "note", style: "margin-bottom:12px" }, "Talk to the same agent from a chat app. Each gateway is a small adapter that starts ordinary turns: same memory, same tools, same guardrails. Only the people on its allowlist are answered; approvals are asked in words (reply yes); /steps shows what the agent did. Tokens are read from environment variables or a .env file and are never stored by Loopwright."),
        h("table", { class: "grid" },
          h("thead", {}, h("tr", {}, h("th", {}, "App"), h("th", {}, "How it connects"), h("th", {}, "Status"), h("th", {}, "Start it"))),
          h("tbody", {}, a.channels.map((c) => h("tr", {},
            h("td", {}, h("b", {}, { whatsapp: "WhatsApp" }[c.name] || c.name[0].toUpperCase() + c.name.slice(1))), h("td", { class: "hint" }, c.how),
            h("td", { class: c.configured && c.allowed ? "pass" : "hint" }, c.configured ? (c.allowed ? "ready" : `token set; add ${c.allow_var}`) : `set ${c.token_var}`),
            h("td", {}, h("code", {}, c.command)))))),
        h("p", { class: "note" }, "Step-by-step setup for each app is in docs/gateways.md. ",
          h("button", { class: "linkish", onclick: () => actions.openConcept("messaging-gateways") }, "Read: messaging gateways"))];
    }
    put(root,
      h("h1", {}, "Automations"),
      h("p", { class: "sub" }, "Three ways the agent works without you typing into this page: on a clock, along a fixed path, and from the chat apps you already use."),
      h("div", { class: "subtabs" }, TABS.map(([id, label]) => h("button", { class: tab === id ? "on" : "", onclick: () => { tab = id; show(); } }, label))),
      pane);
  }
  return { show };
}
