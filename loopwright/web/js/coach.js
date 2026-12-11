// Practice that remembers how you did: spaced-repetition flashcards, "explain it back" after a
// lesson, a timed mock design round, and a judge for one finished turn. The server keeps the record
// in ~/.loopwright/learning.json (loopwright/learn/coach.py); the recorded demo keeps flashcard
// progress in this browser instead, with the same rules.

import { api } from "./api.js";
import { h, put, fmt } from "./util.js";

export const BOXES = [0, 1, 3, 7, 21];        // days until a card is due again, by box; same as coach.py
const DAY = 86400;

// --------------------------------------------------------------- flashcards
const local = {
  get() { try { return JSON.parse(localStorage.getItem("loopwright.cards")) || {}; } catch { return {}; } },
  set(v) { try { localStorage.setItem("loopwright.cards", JSON.stringify(v)); } catch { /* private mode */ } },
};

export function reviewLocally(cards, id, knew, now = Date.now() / 1000) {
  const card = cards[id] || { box: 0, seen: 0, right: 0 };
  card.box = knew ? Math.min(card.box + 1, BOXES.length - 1) : 0;
  card.seen += 1; card.right += knew ? 1 : 0; card.last = now; card.due = now + BOXES[card.box] * DAY;
  cards[id] = card;
  return card;
}

// Due cards first (missed ones before ones never seen), then the rest by when they come due.
export function deckOrder(deck, progress, now = Date.now() / 1000) {
  const key = (c) => { const p = progress[c.id]; return !p ? [1, 0] : [p.due <= now ? 0 : 2, p.due]; };
  return [...deck].sort((a, b) => { const [x, y] = [key(a), key(b)]; return x[0] - y[0] || x[1] - y[1]; });
}

const cardId = (id) => String(id).toLowerCase().replace(/[^a-z0-9-]/g, "").slice(0, 60);

export function createDeck(book) {
  const deck = book.concepts.filter((c) => c.question);
  let progress = null, order = [], at = 0, shown = false;

  async function load() {
    if (progress) return;
    const server = await api.learning().catch(() => null);
    progress = server ? server.cards : local.get();
    order = deckOrder(deck, progress);
  }

  function stats(now = Date.now() / 1000) {
    const rows = deck.map((c) => progress[cardId(c.id)]);
    return { due: rows.filter((p) => p && p.due <= now).length, fresh: rows.filter((p) => !p).length,
             learned: rows.filter((p) => p && p.box >= 3).length, total: deck.length };
  }

  async function answer(c, knew, redraw) {
    const id = cardId(c.id);
    if (api.static) { const all = local.get(); progress[id] = reviewLocally(all, id, knew); local.set(all); }
    else progress[id] = await api.cardReview(id, knew);
    at += 1; shown = false;
    if (at >= order.length) { order = deckOrder(deck, progress); at = 0; }
    redraw();
  }

  function when(p) {
    if (!p) return "new card";
    const days = Math.round((p.due - Date.now() / 1000) / DAY);
    return `box ${p.box + 1} of ${BOXES.length} · ${days <= 0 ? "due now" : `next in ${days} day${days === 1 ? "" : "s"}`} · ${p.right}/${p.seen} right`;
  }

  return {
    async drawList(list) {
      await load();
      const s = stats();
      put(list, h("div", { class: "deck-stats" },
        h("p", {}, h("b", {}, s.due), " due now · ", h("b", {}, s.fresh), " not seen yet · ", h("b", {}, s.learned), ` of ${s.total} learned`),
        h("p", { class: "hint" }, `Spaced repetition: a card you know comes back after 1, 3, 7, then 21 days; one you miss comes back now. Answer out loud before you reveal. ${api.static ? "Progress is kept in this browser." : "Progress is kept in learning.json in your state folder."}`)));
    },
    async drawDetail(detail, pillars, openCard, redraw) {
      await load();
      const c = order[at % order.length];
      const p = progress[cardId(c.id)];
      put(detail, h("div", { class: "inner" },
        h("span", { class: "chip" }, `Card ${(at % order.length) + 1} of ${order.length}`), " ", h("span", { class: "chip" }, when(p)),
        h("div", { class: "qa" }, h("h2", {}, pillars[c.pillar]), h("p", { class: "q" }, c.question),
          shown ? h("div", { class: "a" }, h("p", {}, c.answer)) : h("button", { class: "primary", onclick: () => { shown = true; redraw(); } }, "Show the answer")),
        shown ? h("div", { class: "actions" },
          h("button", { class: "primary", onclick: () => answer(c, true, redraw) }, "I knew it"),
          h("button", { onclick: () => answer(c, false, redraw) }, "Not yet"),
          h("button", { class: "ghost", onclick: () => openCard(c.id) }, `Open the card: ${c.term}`))
          : h("div", { class: "actions" }, h("button", { class: "ghost", onclick: () => { at += 1; redraw(); } }, "Skip"))));
    },
  };
}

// --------------------------------------------------------------- explain it back
export function explainBack(lesson, state, provider) {
  const box = h("div", { class: "explain" });
  const area = h("textarea", { rows: 4, placeholder: "In two or three sentences: what happened, and why does that part of the agent exist?",
                               oninput: () => { state.draft = area.value; } }, state.draft || "");
  const result = h("div", { class: "explain-result" });
  const draw = (r) => put(result, r.error ? h("p", { class: "fail-why" }, r.error) : [
    h("p", {}, h("b", {}, `${Math.round(r.score * 100)}% of the key points`),
      h("span", { class: "hint" }, r.by === "model" ? `  graded by ${r.model}` : "  offline word check, not a judgement")),
    h("ul", { class: "checks" }, r.points.map((x) => h("li", { class: x.covered ? "" : "no" }, h("span", {}, x.point)))),
    r.feedback ? h("p", { class: "hint" }, r.feedback) : null]);
  if (state.result) draw(state.result);
  const check = h("button", { class: "primary", onclick: async () => {
    if (!area.value.trim()) return area.focus();
    check.disabled = true; check.textContent = "Checking...";
    state.result = await api.explain(lesson.id, area.value, provider()).catch((e) => ({ error: e.message }));
    check.disabled = false; check.textContent = "Check it again";
    draw(state.result);
  } }, state.result ? "Check it again" : "Check my explanation");
  return put(box, h("b", {}, "Explain it back"),
    h("p", { class: "hint" }, "Saying it in your own words is how it sticks, and it is what an interviewer asks for. With a real model connected your words are graded against the lesson's key points; offline, it checks which key points your words touch."),
    area, h("div", { class: "row" }, check), result);
}

// --------------------------------------------------------------- a mock design round
export function mockRound(scenario, provider, onDone) {
  const root = h("div", { class: "round" });
  let rubric = [], rounds = [], started = 0, timer = 0, minutes = 45;
  const notes = {};
  const clock = h("b", { class: "round-clock" }, "45:00");

  const tick = () => {
    const left = Math.max(0, minutes * 60 - Math.floor((Date.now() - started) / 1000));
    clock.textContent = `${String(Math.floor(left / 60)).padStart(2, "0")}:${String(left % 60).padStart(2, "0")}`;
    clock.classList.toggle("late", left < 300);
    if (!left) clearInterval(timer);
  };

  async function draw() {
    if (!rubric.length) {
      const data = await api.learning().catch(() => null);
      rubric = data?.rubric || [];
      rounds = (data?.rounds || []).filter((r) => r.scenario === scenario.id);
    }
    if (!rubric.length) return put(root, h("p", { class: "note" }, "Timed rounds are scored and kept by your own Loopwright. Install it and open the cockpit on your computer to practise here."));
    const pick = h("select", { "aria-label": "Length of the round" }, [20, 30, 45].map((m) => h("option", { value: m }, `${m} minutes`)));
    pick.value = String(minutes);
    const history = rounds.length ? h("table", { class: "grid scorecards" },
      h("thead", {}, h("tr", {}, h("th", {}, "When"), ...rubric.map((r) => h("th", { class: "n" }, r.label)), h("th", { class: "n" }, "Total"), h("th", {}, "Scored by"))),
      h("tbody", {}, rounds.slice().reverse().map((r) => h("tr", {},
        h("td", { class: "hint" }, new Date(r.at * 1000).toLocaleDateString()), ...rubric.map((x) => h("td", { class: "n" }, r.scores?.[x.key] ?? "")),
        h("td", { class: "n" }, h("b", {}, `${r.total}/25`)), h("td", { class: "hint" }, r.by === "model" ? "the model" : "you")))))
      : h("p", { class: "hint" }, "No rounds yet on this question.");
    if (!started) {
      return put(root, h("h2", {}, "Practise it as a timed round"),
        h("p", { class: "hint" }, "Set a timer, write your answer under the five headings an interviewer listens for, then score it: a real model scores your notes against the rubric, or you score yourself. Every round is kept, so you can see whether you are improving."),
        h("div", { class: "row" }, pick, h("button", { class: "primary", onclick: () => { minutes = Number(pick.value); started = Date.now(); timer = setInterval(tick, 1000); tick(); draw(); } }, "Start the clock")),
        h("h3", {}, "Your scorecards"), history);
    }
    const self = {};
    const fields = rubric.map((r) => {
      const area = h("textarea", { rows: 3, placeholder: r.what, oninput: () => { notes[r.key] = area.value; } }, notes[r.key] || "");
      const score = h("select", { "aria-label": `Your score for ${r.label}` }, h("option", { value: "" }, "score"), [1, 2, 3, 4, 5].map((n) => h("option", { value: n }, n)));
      score.addEventListener("change", () => { self[r.key] = Number(score.value); });
      return h("div", { class: "round-part" }, h("div", { class: "row" }, h("b", {}, r.label), h("span", { class: "hint" }, r.what), score), area);
    });
    const out = h("div", { class: "round-result" });
    const save = async (useModel) => {
      const body = { scenario: scenario.id, notes, seconds: Math.floor((Date.now() - started) / 1000), use_model: useModel, provider: provider(),
                     self_scores: Object.keys(self).length ? self : null };
      const r = await api.round(body).catch((e) => ({ error: e.message }));
      if (r.error) return put(out, h("p", { class: "fail-why" }, r.error));
      clearInterval(timer); started = 0;
      rounds.push(r.saved);
      put(out, h("p", {}, h("b", {}, `${r.total}/25`), r.by === "model" ? `  scored by ${r.model}` : "  your own scores"),
        r.strongest ? h("p", {}, h("b", {}, "Strongest: "), r.strongest) : null, r.add ? h("p", {}, h("b", {}, "A strong answer would add: "), r.add) : null,
        h("button", { onclick: draw }, "See your scorecards"));
      onDone?.();
    };
    put(root, h("div", { class: "row round-top" }, h("h2", {}, "Your answer"), clock,
        h("button", { class: "ghost", onclick: () => { clearInterval(timer); started = 0; draw(); } }, "Stop")),
      fields,
      h("div", { class: "row" },
        h("button", { class: "primary", onclick: () => save(true) }, "Score it with the model"),
        h("button", { onclick: () => save(false) }, "Save my own scores"),
        h("span", { class: "hint" }, "The scripted model cannot grade: pick a real model in the top bar, or give yourself a score for each part.")),
      out);
  }
  draw();
  return root;
}

// --------------------------------------------------------------- judge one turn
// Cost first: the estimate is shown and nothing is sent until you say so.
export function judgeTurn(m, provider, redraw) {
  const id = m.result?.turn_id;
  if (!m.judge) m.judge = { state: "idle" };
  const j = m.judge;
  const start = async () => {
    j.state = "estimating"; redraw();
    try { j.estimate = await api.judgeEstimate(id, provider()); j.state = "confirm"; }
    catch (e) { j.state = "error"; j.error = e.message; }
    redraw();
  };
  const run = async () => {
    j.state = "judging"; redraw();
    const r = await api.judge(id, provider()).catch((e) => ({ error: e.message }));
    if (r.error) { j.state = "error"; j.error = r.error; } else { j.state = "done"; j.verdict = r; }
    redraw();
  };
  if (j.state === "idle") return h("button", { title: "Have a model grade this turn against a fixed rubric. Shows the cost first.", onclick: start }, "Judge");
  if (j.state === "estimating" || j.state === "judging") return h("span", { class: "judge" }, j.state === "judging" ? "Judging..." : "Working out the cost...");
  if (j.state === "error") return h("span", { class: "judge fail-why" }, j.error, " ", h("button", { class: "linkish", onclick: () => { j.state = "idle"; redraw(); } }, "OK"));
  if (j.state === "confirm") {
    const e = j.estimate;
    if (!e.available) return h("div", { class: "judge" }, "The judge needs a real model (Claude Code, a local model or an API key). The scripted model cannot grade its own answers. ",
      h("button", { class: "linkish", onclick: () => { j.state = "idle"; redraw(); } }, "OK"));
    return h("div", { class: "judge" },
      h("p", {}, `Send this turn to ${e.model} to grade? About ${fmt(e.tokens_in)} tokens in and ${fmt(e.tokens_out)} out, `,
        h("b", {}, e.cost_usd != null ? `about $${e.cost_usd.toFixed(4)}` : e.note || "price unknown"), "."),
      h("p", { class: "hint" }, `The rubric: ${e.rubric}`),
      h("div", { class: "row" }, h("button", { class: "primary", onclick: run }, "Judge it"), h("button", { onclick: () => { j.state = "idle"; redraw(); } }, "Cancel")));
  }
  return h("div", { class: `judge ${j.verdict.pass ? "pass" : "fail"}` },
    h("b", {}, j.verdict.pass ? "Pass" : "Fail"), ` (judged by ${j.verdict.model}). `, j.verdict.reasoning,
    h("span", { class: "hint" }, " Kept as feedback on this turn, so it can become an eval case."));
}
