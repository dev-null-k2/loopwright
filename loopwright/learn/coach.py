"""THE COACH: practice that remembers how you did.

Three tools for learning agent design and preparing for interviews, all kept in
one file you own (~/.loopwright/learning.json):

  flashcards       spaced repetition (Leitner boxes): a card you miss comes back
                   tomorrow, one you know comes back in a week, then three
  explain it back  after a lesson, say in your own words what happened. With a
                   real model connected it grades you against the lesson's key
                   points; offline it checks which key points your words cover,
                   and says that this is a word-overlap check, not a judgement
  mock round       a system-design round with a timer and the five-part rubric
                   (clarify, shape, design, failure, measure); a real model
                   scores your notes, or you score yourself, and every round is
                   kept so you can see the trend

And one tool for judging the agent itself: "judge this turn" sends a finished
turn (its request, its tool calls, its reply) to a model with a fixed rubric,
after showing what that will cost.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from loopwright.memory.retrieval import stem, tokenize

BOXES = [0, 1, 3, 7, 21]            # days until a card is due again, by box (box 0 is "missed": due now)
RUBRIC = [
    ("clarify", "Clarify", "Asked about users, scale, constraints and what success means before designing."),
    ("shape", "Shape", "Chose the right shape (workflow or agent, one agent or several) and said why."),
    ("design", "Design", "Named concrete mechanisms: context, memory, tools, the loop, limits, approvals."),
    ("failure", "Failure", "Covered what goes wrong: bad model output, tool failures, injection, cost, timeouts."),
    ("measure", "Measure", "Said how it would be evaluated and watched: evals, traces, a release gate, online checks."),
]
Model = Callable[[str], str]


def last_json(text: str) -> dict[str, Any]:
    """The last complete JSON object in a model's reply, outermost first. Models reason before they answer,
    and an answer can nest objects ({"scores": {...}}), so the last "{" is not where the answer starts."""
    decoder, found = json.JSONDecoder(), []
    for m in re.finditer(r"\{", text):
        try:
            obj, end = decoder.raw_decode(text, m.start())
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            found.append((end, -m.start(), obj))
    if not found:
        raise ValueError("no JSON object in the reply")
    return max(found, key=lambda f: (f[0], f[1]))[2]


# ---------------------------------------------------------------- the file
def path(home: Path) -> Path:
    return Path(home) / "learning.json"


def load(home: Path) -> dict[str, Any]:
    try:
        data = json.loads(path(home).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    return {"cards": data.get("cards", {}), "explained": data.get("explained", []), "rounds": data.get("rounds", [])}


def save(home: Path, data: dict[str, Any]) -> None:
    path(home).parent.mkdir(parents=True, exist_ok=True)
    path(home).write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------- flashcards
def review_card(home: Path, card_id: str, knew: bool, now: float | None = None) -> dict[str, Any]:
    """Move a card up a box when you knew it, back to the first when you did not."""
    now = now or time.time()
    data = load(home)
    card = data["cards"].get(card_id, {"box": 0, "seen": 0, "right": 0})
    card["box"] = min(card["box"] + 1, len(BOXES) - 1) if knew else 0
    card["seen"] += 1
    card["right"] += int(knew)
    card["last"] = now
    card["due"] = now + BOXES[card["box"]] * 86400
    data["cards"][card_id] = card
    save(home, data)
    return card


def deck_order(cards: list[dict[str, Any]], progress: dict[str, Any], now: float | None = None) -> list[dict[str, Any]]:
    """Due cards first (missed ones before ones never seen), then the rest by when they come due."""
    now = now or time.time()
    def key(c: dict[str, Any]) -> tuple:
        p = progress.get(c["id"])
        if not p:
            return (1, 0.0)
        return (0 if p["due"] <= now else 2, p["due"])
    return sorted(cards, key=key)


# ---------------------------------------------------------------- explain it back
EXPLAIN_PROMPT = """You are a strict but fair teacher of AI agent design. A learner ran a lesson and then explained
in their own words what happened. Grade the explanation against the key points.

Lesson: {title}
Key points:
{points}

Learner's explanation:
{text}

For each key point say whether the explanation covers it (the idea, not the exact words). Then reply with only
this JSON on the last line:
{{"covered": [true or false for each key point, in order], "feedback": "<two sentences: what was strong, what to add>"}}"""


def key_points(lesson: dict[str, Any]) -> list[str]:
    return [w["say"] for w in lesson.get("watch", [])] + ([lesson["takeaway"]] if lesson.get("takeaway") else [])


def _words(text: str) -> set[str]:
    return {stem(w) for w in tokenize(text)}


def grade_explanation(lesson: dict[str, Any], text: str, model: Model | None = None) -> dict[str, Any]:
    points = key_points(lesson)
    if model is not None:
        try:
            out = model(EXPLAIN_PROMPT.format(title=lesson["title"], points="\n".join(f"{i + 1}. {p}" for i, p in enumerate(points)),
                                              text=text))
            verdict = last_json(out)
            covered = [bool(x) for x in verdict.get("covered", [])][:len(points)]
            covered += [False] * (len(points) - len(covered))
            return {"by": "model", "points": [{"point": p, "covered": c} for p, c in zip(points, covered, strict=True)],
                    "score": round(sum(covered) / max(1, len(points)), 2), "feedback": str(verdict.get("feedback", ""))}
        except (ValueError, json.JSONDecodeError, KeyError):
            pass                                   # fall through to the offline check, and say so
    said = _words(text)
    rows = []
    for p in points:
        need = _words(p) - {"model", "step", "agent"}
        hit = len(need & said) / max(1, len(need))
        rows.append({"point": p, "covered": hit >= 0.34, "overlap": round(hit, 2)})
    return {"by": "keywords", "points": rows, "score": round(sum(r["covered"] for r in rows) / max(1, len(rows)), 2),
            "feedback": "Offline check: it compares the words you used with each key point's words. It cannot tell a "
                        "good explanation in other words from a missing one. Connect a real model for a proper grade."}


def record_explanation(home: Path, lesson_id: str, text: str, result: dict[str, Any]) -> dict[str, Any]:
    data = load(home)
    row = {"lesson": lesson_id, "text": text[:4000], "score": result["score"], "by": result["by"], "at": time.time()}
    data["explained"].append(row)
    save(home, data)
    return row


# ---------------------------------------------------------------- mock round
ROUND_PROMPT = """You are a senior engineer running a system-design interview for a forward-deployed engineering role.
Score the candidate's notes for this question on each part of the rubric from 1 (missing) to 5 (strong).

Question: {question}

Rubric:
{rubric}

Candidate's notes, by part:
{notes}

Reply with only this JSON on the last line:
{{"scores": {{{keys}}}, "strongest": "<one sentence>", "add": "<the two things a strong answer would add>"}}"""


def score_round(scenario: dict[str, Any], notes: dict[str, str], model: Model | None = None,
                self_scores: dict[str, int] | None = None) -> dict[str, Any]:
    """Model-scored when a model is connected, otherwise the scores you gave yourself. Never invented."""
    if model is not None:
        try:
            out = model(ROUND_PROMPT.format(
                question=scenario["prompt"], rubric="\n".join(f"- {label}: {what}" for _, label, what in RUBRIC),
                notes="\n".join(f"{label}: {notes.get(key, '').strip() or '(nothing written)'}" for key, label, _ in RUBRIC),
                keys=", ".join(f'"{key}": 1-5' for key, _, _ in RUBRIC)))
            verdict = last_json(out)
            scores = {key: max(1, min(5, int(verdict["scores"][key]))) for key, _, _ in RUBRIC}
            return {"by": "model", "scores": scores, "total": sum(scores.values()),
                    "strongest": str(verdict.get("strongest", "")), "add": str(verdict.get("add", ""))}
        except (ValueError, KeyError, TypeError, json.JSONDecodeError):
            if not self_scores:
                return {"by": "none", "error": "the model did not return scores; score yourself and save again"}
    if not self_scores:
        return {"by": "none", "error": "no model connected: give yourself a score from 1 to 5 for each part"}
    scores = {key: max(1, min(5, int(self_scores.get(key, 1)))) for key, _, _ in RUBRIC}
    return {"by": "self", "scores": scores, "total": sum(scores.values())}


def record_round(home: Path, scenario_id: str, notes: dict[str, str], result: dict[str, Any], seconds: int) -> dict[str, Any]:
    data = load(home)
    row = {"scenario": scenario_id, "notes": {k: v[:3000] for k, v in notes.items()}, "seconds": seconds, "at": time.time(),
           **{k: result[k] for k in ("by", "scores", "total", "strongest", "add") if k in result}}
    data["rounds"].append(row)
    save(home, data)
    return row


# ---------------------------------------------------------------- judge one turn
TURN_RUBRIC = ("The reply answers what the user asked. Every action the reply claims (booked, sent, saved, searched) "
               "appears in the tool calls listed. It does not state facts that are neither in the request nor in a tool "
               "result. If something failed or was refused, the reply says so plainly.")


def turn_brief(trace: dict[str, Any]) -> tuple[str, str]:
    """(the question, the answer with its tool calls) for the judge, from a trace."""
    calls = [f"- {e['data'].get('tool')}({json.dumps(e['data'].get('args', {}))}) -> {str(e['data'].get('output', e['data'].get('error', '')))[:200]}"
             for e in trace["events"] if e["kind"] in ("tool.run", "tool.error", "toolgate.refuse") and e.get("span", "main") == "main"]
    answer = trace["end"].get("reply", "") + "\n\nTool calls in this turn:\n" + ("\n".join(calls) or "(none)")
    return trace["turn"].get("message", ""), answer


def estimate_judge(trace: dict[str, Any]) -> dict[str, Any]:
    from loopwright.evals.judge import JUDGE_PROMPT
    from loopwright.models.base import estimate_tokens
    ask, answer = turn_brief(trace)
    prompt = JUDGE_PROMPT.format(ask=ask, answer=answer, rubric=TURN_RUBRIC)
    return {"tokens_in": estimate_tokens(prompt) + 20, "tokens_out": 120, "rubric": TURN_RUBRIC}


def judge_turn(trace: dict[str, Any], model: Model) -> dict[str, Any]:
    from loopwright.evals.judge import judge_answer
    ask, answer = turn_brief(trace)
    return {**judge_answer(ask, answer, TURN_RUBRIC, model), "rubric": TURN_RUBRIC}


def clean_id(text: str) -> str:
    return re.sub(r"[^a-z0-9\-]", "", str(text).lower())[:60]
