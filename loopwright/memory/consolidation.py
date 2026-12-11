"""CONSOLIDATION: the write path of memory. Deciding *what* is worth keeping.

Reading memory is the easy half. The hard half is writing it without turning
the store into a junk drawer of duplicates, stale facts and things that were
only true for one afternoon. Loopwright writes memory two ways:

  hot path    the model calls the `remember` tool mid-turn. Immediate, costs
              a tool call, and only happens when the model thinks to do it.
  background  THIS FILE. After every few exchanges the recent conversation is
              read once and distilled. Nothing is added to the user's wait.

Background consolidation has two stages, and keeping them separate is the
design decision worth remembering:

  1. EXTRACT   propose candidate facts from the conversation.
               (rules offline; one model call when a real model is connected)
  2. RESOLVE   compare each candidate with what is already stored and choose:
                 ADD     nothing like it exists
                 UPDATE  same subject and attribute, new value: the old row is
                         kept and marked superseded, never overwritten
                 HOLD    kept but not used until the user says yes: something
                         they were not sure of, a private matter about someone
                         else, or a sensitive fact the agent picked up itself
                 ALIAS   another name for someone already known
                 NOOP    already known
                 DROP    a secret, an ID or card number, or not durable
               (always plain code, so the decision is inspectable and testable)

Every kept fact is filed under a subject (the profile, preferences, a person,
a topic or a project: memory/subjects.py) and records whether the user said it
or the agent inferred it.

One episode (a dated one-line summary) is written per batch as well.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from loopwright.events import Recorder
from loopwright.guardrails import contains_secret
from loopwright.memory import subjects as subj
from loopwright.memory.retrieval import cosine, embed
from loopwright.memory.store import Store

STATUS = {"ADD": "ok", "UPDATE": "ok", "ALIAS": "ok", "HOLD": "warn", "NOOP": "skip", "DROP": "warn"}

# attributes that can only have one value at a time: a new value replaces the old
SINGLE_VALUED = {"name", "employer", "location", "works at", "lives in", "timezone", "manager", "role"}

EXTRACT_PROMPT = """Extract durable facts about the user, the people they mention, and their topics and
projects from this conversation. Keep stable preferences, relationships, roles, places and plans, and
instructions for how the assistant should work. Skip one-off requests, small talk, anything about the
assistant's own replies, and anything secret (passwords, card or ID numbers).

Reply with only a JSON list. Each item: {{"text": "<one sentence, third person>",
"subject": "<user, preferences, a person's first name, or a short topic or project name, lower case>",
"kind": "<profile, preferences, person, topic or project>",
"attr": "<a short attribute name when the fact has exactly one value, else empty>",
"stated": <true if the user said it plainly, false if you inferred it or they were unsure>}}

Conversation:
{conversation}"""


@dataclass
class Candidate:
    text: str
    subject: str = "user"
    attr: str = ""
    kind: str = "fact"              # fact | alias
    provenance: str = "stated"      # stated | inferred
    alias: str = ""                 # for kind == "alias": the other name
    name: str = ""                  # how the subject is written ("AK", not "Ak"), for a new subject
    subject_kind: str = ""          # person | project | topic, when the source says so (an imported people/ file)


_WRAPPER = re.compile(r"^\s*(?:please\s+)?(?:remember|note|keep in mind|don'?t forget)(?:\s+that)?[:,]?\s+(.+)$", re.I | re.S)
_PVERBS = r"(prefers|likes|loves|hates|dislikes|works at|lives in|is my|is allergic to|only does|can't do|cannot do|wants|needs)"
_PERSON = re.compile(rf"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)\s+{_PVERBS}\s+"     # the rest stops where the next person starts
                     rf"([^.;!?\n]+?)(?=\s*,?\s+(?:and|but|while)\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?\s+{_PVERBS}\b|[.;!?\n]|$)")
_RELATIONS = (r"(?i:best friend|direct report|sister|brother|wife|husband|partner|girlfriend|boyfriend|fianc[eé]e?|mum|mom|"
              r"mother|dad|father|son|daughter|cousin|aunt|uncle|niece|nephew|grandma|grandmother|grandpa|grandfather|"
              r"colleague|coworker|co-worker|manager|boss|friend|teammate|flatmate|roommate|housemate|neighbou?r|landlord|"
              r"doctor|dentist|cofounder|co-founder|mentor|client|assistant|kid|child)")
_VERBS = (r"(?i:is|isn'?t|prefers|likes|loves|hates|dislikes|works|lives|only|can'?t|cannot|wants|needs|has|doesn'?t|"
          r"does not|eats|drinks|uses|speaks|studies|goes|plays|was|will|always|never)")
_RELATION = re.compile(                      # "my sister AK is allergic to peanuts", "my colleague Alex (AK) prefers mornings"
    rf"\b(?i:my)\s+({_RELATIONS}),?\s+([A-Z][a-z]+|[A-Z]{{2,4}})\b"
    r"(?:\s*\(([A-Z][\w'\-]*(?:\s+[A-Z][\w'\-]+)*)\)|\s*,\s*(?i:also called|also known as|aka|a\.k\.a\.|who goes by|known as)"
    r"\s+([A-Z][\w'\-]*(?:\s+[A-Z][\w'\-]+)*)\s*,?)?"
    rf"(?:\s+({_VERBS}\b[^.;!?\n]*))?")
_DIET = re.compile(r"\bi(?:'m| am| be|'ve become| have become|'ve gone| went)\s+(?:now\s+|also\s+)?(?:a\s+)?"
                   r"(vegetarian|vegan|pescatarian|gluten[- ]free|lactose[- ]intolerant|diabetic|coeliac|celiac|"
                   r"allergic to [^.,;!?\n]+?|teetotal|sober|kosher|halal)(?:\s+now)?(?=[.,;!?\n]|\s+and\b|$)", re.I)
_USER_RULES: list[tuple[re.Pattern[str], str, str]] = [
    (re.compile(r"\b(?:my name is|call me)\s+([A-Z][\w\-]+)", re.I), "User's name is {0}", "name"),
    (re.compile(r"\bi(?:'m| am)?(?: currently)? work(?:ing)? (?:at|for)\s+([^.,;!?\n]+?)(?=\s+and\s+(?:i|my|we)\b|[.,;!?\n]|$)", re.I), "User works at {0}", "employer"),
    (re.compile(r"\bi(?: just)? (?:live in|moved to|am based in|'m based in)\s+([^.,;!?\n]+?)(?=\s+and\s+(?:i|my|we)\b|[.,;!?\n]|$)", re.I), "User lives in {0}", "location"),
    (re.compile(r"\bi(?:'m| am) (?:preparing|studying|interviewing|getting ready) for\s+([^.,;!?\n]+?)(?=\s+and\s+(?:i|my|we)\b|[.,;!?\n]|$)", re.I), "User is preparing for {0}", ""),
    (re.compile(r"\bmy (favou?rite [\w ]{2,24}|manager|role|timezone|time zone|editor|team) is\s+([^.,;!?\n]+)", re.I), "User's {0} is {1}", "{0}"),
    (re.compile(r"\bi (prefer|like|love|enjoy|hate|dislike|don'?t like|can'?t stand|always|never)\s+((?:[^.;!?\n]|\.(?=\d))+)", re.I), "User {0}s {1}", ""),
]


def extract_by_rules(user_messages: list[str]) -> list[Candidate]:
    """Offline extraction: a handful of sentence shapes. It misses plenty,
    which is the honest cost of running without a model; the resolve stage
    below is identical either way."""
    out: list[Candidate] = []
    for message in user_messages:
        wrapped = _WRAPPER.match(message)
        raw = wrapped.group(1).strip() if wrapped else message
        text, hedged = subj.strip_hedges(raw)           # "Alex probably works at Northwind": kept, but as unsure
        provenance = "inferred" if hedged else "stated"
        found = False
        if subj.PREFERENCE.search(text):                 # how the user wants the agent to work
            sentence = re.sub(r"^(?:from now on|going forward)[,:]?\s*", "", text, flags=re.I).strip()
            out.append(Candidate(sentence[0].upper() + sentence[1:], "preferences", provenance=provenance))
            continue
        named: set[str] = set()
        for match in _RELATION.finditer(text):           # "my sister AK ...": who they are to the user, then the rest
            relation, name, alias, rest = match.group(1).lower(), match.group(2), match.group(3) or match.group(4), match.group(5)
            if name.lower() in _NOT_NAMES:
                continue
            named.add(name.lower())
            out.append(Candidate(f"{name} is the user's {relation}", name.lower(), "relation", provenance=provenance, name=name))
            if alias and alias.lower() != name.lower():
                out.append(Candidate(f"{name} is also called {alias}", name.lower(), kind="alias", alias=alias, name=name))
            if rest and rest.strip():
                verb = rest.split()[0].lower()
                attr = "works at" if rest.lower().startswith("works at") else "lives in" if rest.lower().startswith("lives in") \
                    else "prefers" if verb == "prefers" else ""
                out.append(Candidate(f"{name} {rest.strip()}", name.lower(), attr, provenance=provenance, name=name))
            found = True
        for pattern, person, other in subj.ALIASES:      # "Alex's full name is Alex Kim", "AK is Alex"
            for match in pattern.finditer(text):
                name, alias = match.group(person), match.group(other)
                if name.lower() in _NOT_NAMES or alias.lower() == name.lower() or name.lower() in named:
                    continue
                out.append(Candidate(f"{name} is also called {alias}", name.lower(), kind="alias", alias=alias, name=name))
                found = True
        for match in _PERSON.finditer(text):
            words = match.group(1).split()
            while words and words[0].lower() in _NOT_NAMES:        # "Then Alex prefers": the name is Alex
                words = words[1:]
            name, verb, rest = " ".join(words), match.group(2), match.group(3).strip()
            if not name or name.lower() in named:
                continue
            attr = verb if verb in ("works at", "lives in") else ("prefers" if verb == "prefers" else "")
            out.append(Candidate(f"{name} {verb} {rest}", name.lower(), attr, provenance=provenance, name=name))
            found = True
        diet = _DIET.search(text)
        if diet:                                         # "I'm vegetarian now": a fact about the user, and a food cue
            out.append(Candidate(f"User is {diet.group(1).strip()}", "user", "diet" if "allergic" not in diet.group(1).lower() else "",
                                 provenance=provenance))
            found = True
        for pattern, template, attr in _USER_RULES:
            match = pattern.search(text)
            if not match:
                continue
            groups = [g.strip() for g in match.groups()]
            sentence = template.format(*groups).replace("don't likes", "doesn't like").replace("dont likes", "doesn't like")
            sentence = re.sub(r"\b(always|never)s\b", r"\1", sentence)
            out.append(Candidate(sentence, "user", attr.format(*groups).lower() if attr else "", provenance=provenance))
            found = True
        if wrapped and not found:
            project = subj.project_of(text)
            first_person = re.match(r"^(?:i|i'm|i've|my)\b", text, re.I)      # "I have a dog named Max": about the user, not Max
            subject = project[0] if project else "user" if first_person else _guess_subject(text)
            if subject == "user" or first_person:    # "my door code hint is..." -> "User's door code hint is..."
                text = re.sub(r"^my\b", "User's", text, flags=re.I)
                text = re.sub(r"^i('m| am)\b", "User is", text, flags=re.I)
                text = re.sub(r"^i\s+(.+)$", lambda m: "User " + third_person(m.group(1)), text, flags=re.I | re.S)
            out.append(Candidate(text[0].upper() + text[1:], subject, "", provenance=provenance))
    unique: dict[tuple[str, str, str], Candidate] = {}
    for c in out:                                        # the same fact said twice in a batch is one candidate
        unique.setdefault((c.kind, c.subject, c.text.lower()), c)
    return list(unique.values())


_MODALS = {"can", "could", "will", "would", "should", "must", "might", "may", "shall", "was", "did", "used"}
_IRREGULAR = {"have": "has", "do": "does", "go": "goes", "am": "is", "don't": "doesn't", "can't": "can't", "won't": "won't",
              "haven't": "hasn't", "'ve": "has"}


def third_person(rest: str) -> str:
    """The verb after "I", as it reads after "User": "work as a nurse" -> "works as a nurse",
    "currently study law" -> "currently studies law". Modals and past tenses stay as they are."""
    words = rest.split(" ")
    i = 1 if len(words) > 1 and words[0].lower().endswith("ly") else 0      # one adverb first: "currently", "usually"
    word, low = words[i], words[i].lower()
    if low in _IRREGULAR:
        new = _IRREGULAR[low]
    elif low in _MODALS or low.endswith(("ed", "s")) or not low.isalpha():
        new = word
    elif re.search(r"(sh|ch|x|z|o)$", low):
        new = word + "es"
    elif re.search(r"[^aeiou]y$", low):
        new = word[:-1] + "ies"
    else:
        new = word + "s"
    words[i] = new
    return " ".join(words)


_NOT_NAMES = {"i", "the", "user", "please", "what", "when", "can", "could", "my", "our", "this", "that", "they", "then",
              "also", "but", "and", "so", "if", "it", "he", "she", "we", "you", "everyone", "nobody", "somebody", "someone",
              "remember", "note", "now", "today", "tomorrow", "yes", "no", "who", "she's", "he's", "as", "at", "on", "or", "do"}


def _guess_subject(text: str) -> str:
    names = [n for n in re.findall(r"\b([A-Z][a-z]{2,})\b", text[1:]) if n.lower() not in _NOT_NAMES]
    return names[0].lower() if names else "user"


def extract_by_model(conversation: str, small_model) -> list[Candidate]:
    text = small_model(EXTRACT_PROMPT.format(conversation=conversation))
    if "[" not in text:
        return []
    rows = json.loads(text[text.index("["): text.rindex("]") + 1])
    out = []
    for r in rows:
        if not isinstance(r, dict) or not r.get("text"):
            continue
        kind = str(r.get("kind", "")).lower()
        subject = str(r.get("subject", "user")).lower().strip() or "user"
        if kind == "profile":
            subject = "user"
        elif kind in ("preference", "preferences"):
            subject = "preferences"
        out.append(Candidate(str(r["text"]).strip(), subject, str(r.get("attr", "")).lower().strip(),
                             provenance="stated" if r.get("stated", True) is not False else "inferred"))
    return out


def resolve(store: Store, candidate: Candidate, source: str = "") -> dict[str, Any]:
    """Stage 2: ADD, UPDATE, HOLD, ALIAS, NOOP or DROP one candidate against the store.
    `source` says who asked: "remember:<turn>" is the user asking in so many words."""
    text = candidate.text.strip().rstrip(".")
    explicit = source.startswith("remember:")
    if candidate.kind == "alias":
        known = subj.find(store, candidate.subject)
        if not known:
            kind, name = ("person", candidate.name or candidate.subject.capitalize())
            known = store.ensure_subject(subj.slug(candidate.subject), kind, name)
        added = store.add_alias(known["id"], candidate.alias)
        return {"action": "ALIAS" if added else "NOOP", "text": text, "subject": known["id"], "subject_name": known["name"],
                "alias": candidate.alias,
                "why": f"{candidate.alias} is now another name for {known['name']}: a message naming either opens the same memory"
                       if added else f"{candidate.alias} was already a name for {known['name']}"}
    if len(text) < 6:
        return {"action": "DROP", "text": text, "why": "too short to be a fact"}
    if contains_secret(text):
        return {"action": "DROP", "text": "[redacted]", "why": "looks like a credential; never stored"}
    forbidden = subj.never(text)
    if forbidden:
        return {"action": "DROP", "text": "[redacted]", "why": f"contains {forbidden}; never stored, whoever asks"}
    subject_id, subject_kind, subject_name, fact_kind = subj.route(store, text, candidate.subject)
    if candidate.name and not store.subject(subject_id) and subject_id == subj.slug(candidate.name):
        subject_name = candidate.name                       # keep "AK" as written
        if candidate.subject_kind:
            subject_kind = candidate.subject_kind
        elif all(w[:1].isupper() for w in candidate.name.split()):
            subject_kind = "person"                         # "Al Kim" is a person, though two words
    store.ensure_subject(subject_id, subject_kind, subject_name)
    sensitive, cue = subj.sensitivity(text), subj.cue_for(text)
    filed = {"subject": subject_id, "subject_kind": subject_kind, "subject_name": subject_name, "kind": fact_kind,
             "provenance": candidate.provenance, "sensitive": sensitive, "cue": cue}
    hold = ""
    imported = source.startswith("import:")
    picked_up = "brought over from another assistant" if imported else "picked up from the conversation"
    if candidate.provenance == "inferred":
        hold = ("marked as inferred where it came from, so it waits for your OK" if imported else
                "not said plainly (you were not sure, or it was read between the lines), so it waits for your OK")
    elif not explicit and subject_kind == "person" and (subj.FAMILY.search(text) or sensitive):
        hold = (f"a private matter about {subject_name} ({sensitive or 'family'}), {picked_up} "
                "rather than asked for, so it is kept only if you say yes")
    elif not explicit and sensitive:
        hold = f"sensitive ({sensitive}) and {picked_up}, not asked for, so it waits for your OK"
    vec = embed(text)
    same_subject = store.facts_about(subject_id, include_pending=True)
    for fact in same_subject:                                   # already known?
        similarity = cosine(vec, embed(fact["text"]))
        if fact["text"].lower().rstrip(".") == text.lower() or similarity >= 0.9:
            return {"action": "NOOP", "text": text, "why": f"already stored as fact {fact['id']}", "fact_id": fact["id"], **filed}
    if hold:
        new_id = store.add_fact(text, subject_id, candidate.attr, source, kind=fact_kind, provenance=candidate.provenance,
                                status="pending", sensitive=sensitive, cue=cue, why_pending=hold)
        return {"action": "HOLD", "text": text, "fact_id": new_id, "why": hold, "status": "pending", **filed}
    if candidate.attr:                                          # a new value for something single-valued?
        for fact in same_subject:
            if fact["attr"] != candidate.attr or fact["status"] != "active":
                continue
            similarity = cosine(vec, embed(fact["text"]))
            if candidate.attr in SINGLE_VALUED or similarity >= 0.5:
                new_id = store.add_fact(text, subject_id, candidate.attr, source, kind=fact_kind,
                                        provenance=candidate.provenance, sensitive=sensitive, cue=cue)
                store.supersede(fact["id"], new_id)
                return {"action": "UPDATE", "text": text, "fact_id": new_id, "replaces": fact["id"],
                        "old_text": fact["text"], "status": "active", **filed,
                        "why": f"same subject and attribute ({subject_id}.{candidate.attr}); "
                               f"the old fact is kept, marked superseded"}
    new_id = store.add_fact(text, subject_id, candidate.attr, source, kind=fact_kind, provenance=candidate.provenance,
                            sensitive=sensitive, cue=cue)
    where = {"profile": "your profile", "preferences": "your preferences"}.get(subject_kind, f"{subject_name} ({subject_kind})")
    why = f"nothing like it was stored; filed under {where}"
    if sensitive:
        why += f"; marked sensitive ({sensitive}), so it never goes into every prompt"
    if cue:
        why += f"; checked before any request about {cue}"
    return {"action": "ADD", "text": text, "fact_id": new_id, "status": "active", "why": why, **filed}


def consolidate(store: Store, session: str, rec: Recorder, *, every: int = 3, force: bool = False,
                small_model=None) -> dict[str, Any]:
    """Run the background write if enough has been said since the last one."""
    pending = store.unconsolidated(session)
    user_messages = [m["content"] for m in pending if m["role"] == "user"]
    if not user_messages or (len(user_messages) < every and not force):
        rec.emit("consolidate.wait", "consolidate", f"Consolidation waits ({len(user_messages)}/{every} exchanges)",
                 "Memory is distilled in batches, not after every message. That keeps the cost off the "
                 "hot path and lets one pass see several messages together.",
                 src="working", status="skip", data={"pending": len(user_messages), "every": every})
        return {"ran": False}

    conversation = "\n".join(f"{m['role']}: {m['content']}" for m in pending)
    try:
        if small_model is not None:
            candidates, how = extract_by_model(conversation, small_model), "model"
        else:
            candidates, how = extract_by_rules(user_messages), "rules"
    except Exception as exc:
        candidates, how = extract_by_rules(user_messages), f"rules (model extraction failed: {type(exc).__name__})"
    rec.emit("consolidate.extract", "consolidate", f"Extracted {len(candidates)} candidate fact(s) by {how}",
             "Stage 1 of the write path: read the recent exchanges once and propose what might be worth "
             "keeping. Nothing is stored yet.",
             src="working", data={"how": how, "messages": len(pending),
                                  "candidates": [c.__dict__ for c in candidates]})

    decisions = []
    for candidate in candidates:
        decision = resolve(store, candidate, source=f"consolidation:{rec.turn_id}")
        decisions.append(decision)
        status = STATUS[decision["action"]]
        rec.emit("consolidate.resolve", "semantic", f"{decision['action']}: {decision['text'][:70]}",
                 "Stage 2: compare the candidate with what is stored. " + decision["why"] + ".",
                 src="consolidate", status=status, data=decision)

    episode = _episode(pending)
    episode_id = store.add_episode(episode, session)
    rec.emit("consolidate.episode", "episodic", "Wrote one episode",
             "Episodic memory keeps *what happened and when* as a dated summary, separate from the "
             "timeless facts in semantic memory.",
             src="consolidate", data={"episode_id": episode_id, "summary": episode})
    store.mark_consolidated([m["id"] for m in pending])
    counts = {a: sum(1 for d in decisions if d["action"] == a) for a in STATUS}
    return {"ran": True, "decisions": decisions, "episode": episode, **counts}


def _episode(messages: list[dict[str, Any]]) -> str:
    """An extractive one-liner: what the user asked for, in their words."""
    asks = [re.sub(r"\s+", " ", m["content"]).strip()[:90] for m in messages if m["role"] == "user"]
    return "User said: " + " | ".join(asks[:4]) + (f" (+{len(asks) - 4} more)" if len(asks) > 4 else "")
