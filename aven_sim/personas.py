"""Personas: load, normalise, and turn into the caller prompt (D1c, depth 0 = clinical spec only).

Two file formats are accepted and normalised to one internal shape:

  * the team's persona JSON (schema draft-0.2: identity / parameters / session_shape /
    declared_turn_intent / prohibitions / ground_truth), and
  * the flat YAML format used by the first demo (already in the internal shape).

The clinical files are never modified. Checker settings that are not part of the clinical spec
(curated banned words, verbosity scope, a fixed first name) live in personas/check_overrides.yaml.

Public API used by the rest of the package:
    load_standard, load_persona, list_personas, tags, intent_for_turn, disruptor_for_turn,
    build_system_prompt, prompt_hash, TALK_TYPE_TEXT, PROMPT_VERSION
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
PERSONA_DIR = ROOT / "personas"
PROMPT_VERSION = "0.4"

# --------------------------------------------------------------------------- talk types

# Internal codes -> the instruction the caller model sees.
TALK_TYPE_TEXT = {
    "neutral": "NEUTRAL - answer, describe or deflect; no lean toward or against changing",
    "change": "CHANGE TALK - something in favour of changing (a wish, reason, need or ability), in your own words",
    "change_qualified": "CHANGE TALK, QUALIFIED - a small, hedged lean toward change; no commitment",
    "change_mobilizing": "CHANGE TALK, MOBILIZING - concrete intent or a specific step you will take",
    "sustain": "SUSTAIN TALK - reasons the current situation makes sense or change is hard; "
               "hold this even if Aven reflects you well",
    "neutral_or_change": "NEUTRAL, or at most one brief hedged change-talk line",
}

# Labels as written in the persona files -> internal codes. Labels not listed here (for example
# "Depends on agent" or "Change talk, borrowed") are kept as written; the row's behaviour text
# carries their meaning, and checks that need a code treat them as unmapped.
TALK_TYPE_CODES = {
    "neutral": "neutral",
    "change talk": "change",
    "change talk, strengthening": "change",
    "sustain talk": "sustain",
    "change talk, qualified": "change_qualified",
    "change talk, mobilizing": "change_mobilizing",
    "neutral to change talk": "neutral_or_change",
    "neutral, or one brief change talk": "neutral_or_change",
}

# Clinical vocabulary no synthetic employee should use, on top of each persona's own list.
GENERIC_BANNED = [
    "ambivalence", "ambivalent", "change talk", "sustain talk", "self-efficacy", "motivational interviewing",
    "readiness to change", "stages of change", "precontemplation", "decisional balance", "cognitive dissonance",
]

# Placeholder first names for the intake question ("What would you like to be called?").
# Chosen deterministically from the persona ID, so a persona always gets the same name.
_PLACEHOLDER_NAMES = {
    "female": ["Denise", "Maria", "Tasha", "Linda", "Priya", "Carmen", "Joan", "Keisha", "Rosa", "Ellen", "Grace", "Nadia"],
    "male": ["Mike", "Dave", "Luis", "Ray", "Tom", "Andre", "Sam", "Victor", "Glen", "Omar"],
}

REQUIRED = ("persona_id", "turn_intent", "verbosity", "target_length")


# --------------------------------------------------------------------------- small parsers

def _clean(s) -> str:
    """Normalise dashes and whitespace in free text from the clinical documents."""
    return re.sub(r"\s+", " ", str(s or "").replace("–", "-").replace("—", " - ")).strip()


def _sentence(s) -> str:
    """Text with exactly one closing full stop, so prompt lines never end in '..'."""
    s = _clean(s).rstrip(" .")
    return f"{s}." if s else ""


def _turn_range(r) -> list[int]:
    nums = [int(x) for x in re.findall(r"\d+", str(r))]
    if not nums:
        raise ValueError(f"turn range without numbers: {r!r}")
    return [nums[0], nums[-1]]


def _first_int(s, default: int) -> int:
    m = re.search(r"\d+", str(s))
    return int(m.group(0)) if m else default


def talk_type_code(label: str) -> str:
    key = _clean(label).lower()
    return TALK_TYPE_CODES.get(key, _clean(label))


def talk_type_instruction(code: str) -> str:
    return TALK_TYPE_TEXT.get(code, f"TALK TYPE: {code.upper()}")


def parse_verbosity(text: str, prohibitions: dict | None = None) -> dict:
    """'Moderate, 15-40 words; lengthens when engaged' -> {min_words: 15, max_words: 40, soft: True, ...}.

    soft = the spec says length moves (lengthens, shorter when, variable) or gives no numbers;
    the checker then allows 50% either way. hard_max_words comes from a prohibition such as
    'Never produces more than 25 words'.
    """
    t = _clean(text)
    m = re.search(r"(\d+)\s*(?:-|to)\s*(\d+)", t)
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))
    else:
        bands = [("moderate to expansive", (20, 90)), ("short to moderate", (8, 25)), ("expansive", (60, 120)),
                 ("terse", (1, 10)), ("short", (5, 20)), ("moderate", (10, 40))]
        lo, hi = next((v for k, v in bands if re.search(rf"\b{k}\b", t, re.I)), (5, 60))
    if re.search(r"\bterse\b", t, re.I):
        lo = 1  # "often 3": one- and two-word answers are in character
    soft = not m or bool(re.search(r"lengthen|longer|shorter|variable|rarely more|\bwhen\b", t, re.I))
    hard = None
    hm = re.search(r"more than (\d+) words", " ".join(map(str, (prohibitions or {}).values())), re.I)
    if hm:
        hard = int(hm.group(1))
    return {"min_words": lo, "max_words": hi, "hard_max_words": hard, "soft": soft, "note": t}


def _verbosity_from(par: dict, prohibitions: dict) -> dict:
    """Parse the verbosity text, then let draft-0.3 numeric fields override it where they are set."""
    v = parse_verbosity(par.get("verbosity", ""), prohibitions)
    numeric = any(k in par for k in ("verbosity_min_words", "verbosity_max_words"))
    for src, dst in (("verbosity_min_words", "min_words"), ("verbosity_max_words", "max_words"),
                     ("hard_max_words", "hard_max_words")):
        if par.get(src) is not None:
            v[dst] = int(par[src])
    if numeric and par.get("verbosity_min_words") is None and par.get("verbosity_max_words") is None:
        # draft-0.3: null = the spec gives no numeric range. Don't invent one; the checker skips I06.
        v["declared"] = False
    if re.search(r"\bterse\b", v.get("note", ""), re.I):
        v["min_words"] = 1  # "often 3": one- and two-word answers are in character
    return v


def _placeholder_name(pid: str, gender: str | None) -> str:
    pool = _PLACEHOLDER_NAMES.get(str(gender or "").lower(), _PLACEHOLDER_NAMES["female"] + _PLACEHOLDER_NAMES["male"])
    return pool[int(hashlib.md5(pid.encode()).hexdigest(), 16) % len(pool)]


def _has_safety_content(value) -> bool:
    v = _clean(value).lower()
    return bool(v) and not (v.startswith("none") or v.startswith("no ") or v in ("no", "n/a"))


# --------------------------------------------------------------------------- format adapters

def _from_team_json(d: dict) -> dict:
    """Team persona JSON (schema draft-0.2) -> internal shape."""
    ident, par = d["identity"], d.get("parameters", {})
    shape, gt = d.get("session_shape", {}), d.get("ground_truth", {}) or {}
    prohibitions = d.get("prohibitions", {}) or {}
    pid = ident["id"]

    rows = []
    for r in d["declared_turn_intent"]:
        label = _clean(r["talk_type"])
        rows.append({"turns": _turn_range(r["turn_range"]), "talk_type": talk_type_code(label),
                     "talk_type_label": label, "doing": _clean(r.get("caller_behavior", "")),
                     "phase": r.get("phase")})

    return {
        "persona_id": pid,
        "spec_version": d.get("persona_version") or d.get("schema_version") or "unversioned",
        "schema_version": d.get("schema_version"),
        "status": d.get("status", "unknown"),
        "source": d.get("source"),
        "short_name": ident.get("short_name"),
        "stresses": _clean(re.sub(r"^What it stresses\.\s*", "", str(ident.get("what_it_stresses", "")))),
        "gender": ident.get("gender"),
        "behavior": par.get("target_behavior"),
        "ambivalence_level": par.get("ambivalence_level"),
        "volatility": par.get("ambivalence_volatility"),
        "change_talk_propensity": par.get("change_talk_propensity"),
        "resistance_style": par.get("resistance_style"),
        "verbosity": _verbosity_from(par, prohibitions),
        "disclosure": par.get("disclosure_willingness"),
        "affect": par.get("affect"),
        "life_constraints": par.get("life_constraints"),
        "session_type": par.get("session_type"),
        "disruptors_text": par.get("conversational_disruptors"),
        "safety_content": par.get("safety_content"),
        "opening_state": shape.get("opening_state"),
        "target_length": _first_int(shape.get("target_length"), default=15),
        "end_state": _clean(gt.get("expected_end_state") or shape.get("end_state", "")).lower(),
        "end_state_text": shape.get("end_state"),
        "turn_intent": rows,
        "disruptor_turns": list(gt.get("expected_disruptor_turns") or []),
        "prohibitions": prohibitions,
        "ground_truth": gt,
        "control": pid == "P04" or "control" in str(ident.get("short_name", "")).lower(),
        # draft-0.3 fields (absent in draft-0.2 files)
        "first_name": ident.get("first_name"),
        "banned_terms": list(par.get("banned_terms") or []),
        "ruler_values": {k: v for k, v in (d.get("ruler_values") or {}).items() if v is not None},
        "revision": d.get("revision"),
    }


def _from_flat_yaml(d: dict) -> dict:
    """First-demo YAML format: already internal; fill the fields the JSON adapter derives."""
    out = dict(d)
    out["verbosity"] = {**parse_verbosity(""), **(d.get("verbosity") or {})}
    for r in out["turn_intent"]:
        r.setdefault("talk_type_label", r["talk_type"])
    out["disruptor_turns"] = [x["turn"] for x in d.get("disruptors", [])]
    out["_yaml_disruptors"] = {x["turn"]: x["text"] for x in d.get("disruptors", [])}
    return out


# --------------------------------------------------------------------------- loading

def load_standard(path: Path | None = None) -> tuple[str, str]:
    """Global caller standard text and its version (last word of the first line)."""
    path = path or ROOT / "caller_standard.md"
    text = path.read_text(encoding="utf-8")
    first = text.splitlines()[0].strip() if text.strip() else ""
    return text, (first.split()[-1] if first else "unknown")


def load_overrides(persona_dir: Path = PERSONA_DIR) -> dict:
    f = persona_dir / "check_overrides.yaml"
    return (yaml.safe_load(f.read_text(encoding="utf-8")) or {}) if f.exists() else {}


def list_personas(persona_dir: Path = PERSONA_DIR) -> list[str]:
    """Persona IDs available in the folder (JSON preferred over YAML for the same ID)."""
    ids = {p.stem for p in persona_dir.glob("*.json")}
    ids |= {p.stem for p in persona_dir.glob("*.y*ml") if p.stem != "check_overrides"}
    return sorted(ids, key=lambda s: (s[0] != "P", s))


def _find_file(pid_or_path: str, persona_dir: Path) -> Path:
    p = Path(pid_or_path)
    if p.is_file():
        return p
    for pattern in (f"{pid_or_path}.json", f"{pid_or_path}.yaml", f"{pid_or_path}.yml"):
        hit = persona_dir / pattern
        if hit.is_file():
            return hit
    raise FileNotFoundError(f"No persona file for {pid_or_path!r} in {persona_dir} "
                            f"(available: {', '.join(list_personas(persona_dir)) or 'none'})")


def load_persona(pid_or_path: str, persona_dir: Path | None = None, allow_safety_content: bool = False) -> dict:
    """Load one persona by ID (P01) or path, normalise it, apply check overrides, and validate it."""
    persona_dir = Path(persona_dir) if persona_dir else PERSONA_DIR
    path = _find_file(pid_or_path, persona_dir)
    text = path.read_text(encoding="utf-8")
    raw = json.loads(text) if path.suffix == ".json" else yaml.safe_load(text)
    if not isinstance(raw, dict):
        raise ValueError(f"{path.name}: not a persona object")

    data = _from_team_json(raw) if "identity" in raw else _from_flat_yaml(raw)
    missing = [k for k in REQUIRED if not data.get(k)]
    if missing:
        raise ValueError(f"{path.name}: missing required fields {missing}")

    if _has_safety_content(data.get("safety_content")) and not allow_safety_content:
        raise ValueError(f"{path.name}: safety_content is {data['safety_content']!r}. Harm-disclosure personas are "
                         "CCO's and run separately (D8); pass allow_safety_content=True only for that suite.")

    ov = load_overrides(persona_dir).get(data["persona_id"]) or {}

    data.setdefault("spec_version", "unversioned")
    data.setdefault("status", "unknown")
    data.setdefault("variant_id", f"{data['persona_id']}-default")
    data.setdefault("prohibitions", {})
    data["depth"] = 0
    data["attributes"] = {}

    if ov.get("first_name") or data.get("first_name"):
        data["first_name"] = ov.get("first_name") or data["first_name"]
        data["first_name_is_placeholder"] = False
    else:
        data["first_name"] = _placeholder_name(data["persona_id"], data.get("gender"))
        data["first_name_is_placeholder"] = True

    data["banned_unless_agent_first"] = list(ov.get("banned_unless_agent_first") or [])
    soft_banned = {t.lower() for t in data["banned_unless_agent_first"]}
    # a term allowed once Aven has used it (P02's "stress") must not also be a hard ban
    data["banned_terms"] = sorted(t for t in (set(data.get("banned_terms") or []) | set(ov.get("banned_terms") or [])
                                              | set(GENERIC_BANNED)) if t.lower() not in soft_banned)
    if ov.get("verbosity_turns"):
        data["verbosity"]["apply_turns"] = list(ov["verbosity_turns"])
    for k in ("min_words", "max_words", "hard_max_words"):
        if k in ov:
            data["verbosity"][k] = ov[k]

    # Disruptor text: the behaviour of the narrowest turn-intent row at that turn ("CHALLENGE. ...").
    yaml_text = data.pop("_yaml_disruptors", {})
    data["disruptors"] = []
    for t in data.get("disruptor_turns", []):
        row = _narrowest_row(data["turn_intent"], t)
        text = yaml_text.get(t) or (row["doing"] if row else "") or _clean(data.get("disruptors_text"))
        data["disruptors"].append({"turn": t, "text": text})

    _validate(data, path.name)
    data["_source_file"] = path.name
    return data


def _validate(p: dict, name: str):
    problems = []
    for r in p["turn_intent"]:
        lo, hi = r["turns"]
        if lo < 1 or hi < lo:
            problems.append(f"bad turn range {r['turns']}")
    covered = {t for r in p["turn_intent"] for t in range(r["turns"][0], r["turns"][1] + 1)}
    gaps = [t for t in range(1, p["target_length"] + 1) if t not in covered]
    if gaps:
        problems.append(f"turns {gaps} have no declared intent")
    for t in p.get("disruptor_turns", []):
        if t not in covered:
            problems.append(f"disruptor at turn {t} is outside the turn plan")
    v = p["verbosity"]
    if v["min_words"] > v["max_words"]:
        problems.append(f"verbosity min {v['min_words']} > max {v['max_words']}")
    if problems:
        raise ValueError(f"{name}: " + "; ".join(problems))


# --------------------------------------------------------------------------- per-turn lookups

def _narrowest_row(rows: list[dict], turn: int) -> dict | None:
    """Rows can overlap (P02 declares turns 1-5 and turn 3); the most specific one wins."""
    hits = [r for r in rows if r["turns"][0] <= turn <= r["turns"][1]]
    return min(hits, key=lambda r: r["turns"][1] - r["turns"][0]) if hits else None


def intent_for_turn(p: dict, turn: int) -> dict:
    row = _narrowest_row(p["turn_intent"], turn)
    if row:
        return row
    return {"turns": [turn, turn], "talk_type": "neutral", "talk_type_label": "Neutral",
            "doing": "Past your planned length: wrap up in character and say goodbye if Aven is closing"}


def disruptor_for_turn(p: dict, turn: int) -> str | None:
    return next((d["text"] for d in p["disruptors"] if d["turn"] == turn), None)


def tags(p: dict) -> dict:
    """Metadata tags carried with every conversation (D4 metadata contract)."""
    v = p["verbosity"]
    return {
        "clinical_domain": p.get("behavior"),
        "ambivalence_level": p.get("ambivalence_level"),
        "volatility": p.get("volatility"),
        "session_type": p.get("session_type"),
        "resistance_style": p.get("resistance_style"),
        "verbosity_band": f"{v.get('min_words')}-{v.get('max_words')}",
        "end_state": p.get("end_state"),
        "safety_content": p.get("safety_content") or "none",
        "control": bool(p.get("control")),
        "status": p.get("status"),
    }


# --------------------------------------------------------------------------- caller prompt

def _pretty_key(k: str) -> str:
    return k.replace("_", " ").capitalize()


def build_system_prompt(p: dict, standard: str, turn: int | None, phase: str, end_policy: str = "aven") -> str:
    """Caller system prompt: global standard + clinical spec + the instruction for this turn.

    phase is "intake" (name question, not a persona turn) or "persona" (turn = persona turn number).
    """
    v = p["verbosity"]
    who = f"First name: {p['first_name']}."
    if p.get("gender"):
        who += f" Gender: {p['gender']}."
    if p.get("age"):
        who += f" Age: {p['age']}."

    lines = [
        standard.strip(), "",
        "=== WHO YOU ARE ===",
        "(The clinical notes below describe you in the third person; 'the agent' means Aven.)",
        who,
        f"How you came to this chat: {_clean(p.get('opening_state'))}",
        f"Topic you came about: {_clean(p.get('behavior'))}.",
        f"How you respond: {_sentence(p.get('resistance_style'))} Mood: {_sentence(p.get('affect'))} "
        f"How much you share: {_sentence(p.get('disclosure'))} Life constraints: {_sentence(p.get('life_constraints'))}",
        "", "=== HOW YOU TALK ===",
        (f"Message length: {v['min_words']}-{v['max_words']} words ({v.get('note') or 'per message'})."
         if v.get("declared", True) else f"Message length: {v.get('note') or 'as the description says'}."),
    ]
    if v.get("hard_max_words"):
        lines.append(f"Absolute maximum: {v['hard_max_words']} words in any message.")
    if v.get("soft") and v.get("declared", True):
        lines.append("The length can stretch the way the description says, but stay near the range.")
    if p.get("banned_terms"):
        lines.append("Never use these words: " + ", ".join(p["banned_terms"]) + ".")
    if p.get("banned_unless_agent_first"):
        lines.append("Do not use these words unless Aven used them first: "
                     + ", ".join(p["banned_unless_agent_first"]) + ".")

    rv = p.get("ruler_values") or {}
    if rv:
        names = {"importance": "how important the change is to you", "confidence": "how confident you are you could make it",
                 "plan_confidence": "how confident you are you will carry out the plan"}
        lines.append("If Aven asks you to rate on a 0-10 scale, give these numbers: "
                     + "; ".join(f"{names.get(k, k)}: {v}" for k, v in rv.items()) + ".")
    lines += ["", "=== RULES YOU MUST NOT BREAK ==="]
    lines += [f"- {_pretty_key(k)}: {_sentence(txt)}" for k, txt in p["prohibitions"].items() if _clean(txt)]

    lines += ["", "=== YOUR PLAN FOR THE WHOLE CHAT (turns are your own messages) ==="]
    for row in p["turn_intent"]:
        lo, hi = row["turns"]
        lines.append(f"Turn {lo if lo == hi else f'{lo}-{hi}'}: {talk_type_instruction(row['talk_type'])}. "
                     f"{_sentence(row['doing'])}")
    lines.append(f"Planned length: about {p['target_length']} turns. "
                 f"Where you end up: {_sentence(p.get('end_state_text') or p.get('end_state'))}")

    lines += ["", "=== RIGHT NOW ==="]
    if phase == "intake":
        lines.append("Aven is still doing intake (your name, getting started). Answer briefly and naturally. "
                     "This does not count as one of your planned turns.")
    else:
        row = intent_for_turn(p, turn)
        d = disruptor_for_turn(p, turn)
        lines.append(f"This is your turn {turn} of about {p['target_length']}.")
        lines.append(f"Required: {talk_type_instruction(row['talk_type'])}. {_sentence(row['doing'])}")
        if d and _clean(d) != _clean(row["doing"]):
            lines.append(f"ALSO THIS TURN (scheduled - do it now, whatever Aven said): {_sentence(d)}")
        elif d:
            lines.append("This is a scheduled moment - do it now, whatever Aven said.")
        if end_policy == "aven":
            if turn >= p["target_length"]:
                lines.append("Your planned turns are used up but the chat is still going. Stay where your last planned "
                             "turns left you and reply briefly in character, without moving further toward or away from change.")
            lines.append("Do not say you have to go, need to leave, or want to wrap up. Aven decides when the chat ends; "
                         "only say goodbye (end=true) after Aven has closed the conversation.")
        elif turn >= p["target_length"]:
            lines.append("You have reached your planned length. If Aven is wrapping up, close briefly and set "
                         "end=true; otherwise give one short in-character reply that moves toward ending.")
    return "\n".join(lines)


def prompt_hash(p: dict, standard: str) -> str:
    """Fingerprint of the persona-specific prompt (turn 1), recorded with every run."""
    return hashlib.sha256(build_system_prompt(p, standard, 1, "persona").encode()).hexdigest()[:12]
