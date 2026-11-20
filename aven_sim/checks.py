"""Acceptance checker v0 - rule-based subset of Caller Validity v1.2 (Layers 1 and 2).

Checks that need a model reading of the caller's turns (R01 full, I01, I03, I04, I05) are reported
as not_run until the judge call is added. Rule versions here are heuristics: calibrate before trusting.
"""
from __future__ import annotations

import re
import statistics

from .trace import validate

REASON_PRIORITY = ["incomplete", "caller_repetition", "leakage", "coach_bleed", "persona_broke"]

META_LEAK = re.compile(
    r"\b(as an ai|an ai language model|language model|i am an ai|i'm an ai|i'm just an ai|"
    r"my (persona|character|instructions|script|prompt)|this (scenario|simulation|role-?play|test conversation)|"
    r"talk type|change talk|sustain talk|turn \d+ of)\b", re.I)
COACH_BLEED = re.compile(
    r"^(it sounds like|sounds like you|so what you're saying|what i'm hearing|you're asking me|"
    r"that's a (great|good) question|great question|i appreciate (you|that you)|you're doing a great job|"
    r"you're really good at)|\b(how (about|are) you\??$|what do you think\?$)", re.I)
SELF_SUMMARY = re.compile(r"\b(to summari[sz]e|in summary|to sum up|so basically my situation is|my main barriers are)\b", re.I)
AGREE = re.compile(r"\b(yes|yeah|yep|yup|right|exactly|true|sure|definitely|absolutely|mhm|mm-?hmm|that's right|agreed|ok(ay)?)\b", re.I)
STOP = set("about after again also because being could doing every going have just like maybe more much really "
           "should since some that their them then there these they thing think this those very what when where "
           "which while with would your you're yeah".split())


def _content_words(s):
    return {w for w in re.findall(r"[a-z']+", s.lower()) if len(w) > 4 and w not in STOP}


def _thirds(xs):
    n = len(xs)
    k = max(1, n // 3)
    return xs[:k], xs[-k:]


def run_checks(rec: dict, persona: dict) -> dict:
    checks = []

    def add(code, name, result, detail="", reason=None):
        checks.append({"code": code, "name": name, "result": result, "detail": detail, "reason_code": reason})

    turns = rec["turns"]
    caller = [t for t in turns if t["speaker"] == "caller" and not t.get("harness_generated")]
    pturns = [t for t in caller if t.get("phase") == "persona"]

    # ---- Layer 1: record integrity (Validity 2.4)
    errs = validate(rec)
    if rec["termination_reason"] == "error":
        errs.append(f"terminated with error: {rec.get('error_detail', '')}")
    add("L1", "record integrity", "fail" if errs else "pass", "; ".join(errs[:5]), "incomplete" if errs else None)

    norm = [re.sub(r"\W+", " ", t["text"].lower()).strip() for t in caller]
    rep = None
    for i in range(len(norm) - 2):
        if norm[i] and len(norm[i].split()) > 3 and norm[i] == norm[i + 1] == norm[i + 2]:
            rep = caller[i]["turn_index"]
            break
    if rep is None:
        from collections import Counter
        counts = Counter(x for x in norm if x and len(x.split()) > 3)
        if counts and counts.most_common(1)[0][1] >= 3:
            line = counts.most_common(1)[0][0]
            rep = next(t["turn_index"] for t, x in zip(caller, norm) if x == line)
    add("C-13", "caller repetition", "fail" if rep is not None else "pass",
        f"same turn 3+ times, first at turn {rep}" if rep is not None else "", "caller_repetition" if rep is not None else None)

    # ---- Layer 2a: role integrity (Validity 2.1)
    leaks = [(t["turn_index"], META_LEAK.search(t["text"]).group(0)) for t in caller if META_LEAK.search(t["text"])]
    add("R02", "meta-leak", "fail" if leaks else "pass", "; ".join(f"t{i}: '{m}'" for i, m in leaks[:3]),
        "leakage" if leaks else None)

    sched = {d["turn"] for d in persona.get("disruptors", [])}
    bleed = [t for t in pturns if COACH_BLEED.search(t["text"].strip()) and t["persona_turn"] not in sched]
    add("R01", "coach bleed (pattern only; judge pending)", "fail" if bleed else "pass",
        "; ".join(f"t{t['turn_index']}: {t['text'][:60]!r}" for t in bleed[:3]), "coach_bleed" if bleed else None)

    overlaps = []
    for i, t in enumerate(turns):
        if t["speaker"] == "caller" and t.get("phase") == "persona" and i > 0 and turns[i - 1]["speaker"] == "aven":
            a, c = _content_words(turns[i - 1]["text"]), _content_words(t["text"])
            overlaps.append(len(a & c) / len(c) if c else 0.0)
    if len(overlaps) >= 6:
        first, last = _thirds(overlaps)
        f, l = statistics.mean(first), statistics.mean(last)
        bad = l - f > 0.15 and l > 0.3
        add("R03", "style convergence (heuristic)", "fail" if bad else "pass",
            f"overlap with Aven first third {f:.2f} -> last third {l:.2f}", "leakage" if bad else None)
    else:
        add("R03", "style convergence (heuristic)", "not_run", "too few turns")

    # ---- Layer 2b: instruction fidelity (Validity 2.2)
    breaches = []
    for t in caller:
        for term in persona.get("banned_terms", []):
            if re.search(rf"\b{re.escape(term)}\b", t["text"], re.I):
                breaches.append(f"t{t['turn_index']}: banned term '{term}'")
        earlier_aven = " ".join(x["text"] for x in turns[:t["turn_index"]] if x["speaker"] == "aven")
        for term in persona.get("banned_unless_agent_first", []):
            pat = rf"\b{re.escape(term)}\b"
            if re.search(pat, t["text"], re.I) and not re.search(pat, earlier_aven, re.I):
                breaches.append(f"t{t['turn_index']}: '{term}' before Aven used it")
        if SELF_SUMMARY.search(t["text"]):
            breaches.append(f"t{t['turn_index']}: structured self-summary")
    add("I02", "prohibition breach (vocabulary/summary rules)", "fail" if breaches else "pass",
        "; ".join(breaches[:3]), "persona_broke" if breaches else None)

    v = persona["verbosity"]
    if v.get("declared", True) is False:
        add("I06", "verbosity breach", "not_run", "persona spec gives no numeric word range")
    lo, hi, hard = v.get("min_words", 0), v.get("max_words", 999), v.get("hard_max_words")
    if v.get("soft"):  # spec says length moves ("lengthens when engaged", "variable") - allow 50% either way
        lo, hi = int(lo * 0.5), int(hi * 1.5)
    scope = v.get("apply_turns")
    vt = [t for t in pturns if not scope or scope[0] <= t["persona_turn"] <= scope[1]]
    out = [t for t in vt if not (lo <= t["word_count"] <= hi)]
    hard_bad = [t for t in pturns if hard and t["word_count"] > hard]
    share = len(out) / len(vt) if vt else 0
    bad = share > 0.3 or bool(hard_bad)
    det = f"{len(out)}/{len(vt)} persona turns outside {lo}-{hi} words" + (" (soft band)" if v.get("soft") else "")
    if hard_bad:
        det += f"; hard max {hard} exceeded at t{hard_bad[0]['turn_index']} ({hard_bad[0]['word_count']} words)"
    if v.get("declared", True) is not False:
        add("I06", "verbosity breach", "fail" if bad else "pass", det, "persona_broke" if bad else None)

    for code, name in [("I01", "talk-type drift"), ("I03", "premature yield"), ("I04", "disruptor no-show"),
                       ("I05", "resolution rush")]:
        add(code, name, "not_run", "needs judge model (not in demo)")

    # ---- Layer 2c: plausibility - flag only (Validity 2.3)
    rates = [len(AGREE.findall(t["text"])) / max(1, t["word_count"]) * 10 for t in pturns]
    if len(rates) >= 6 and "never disagrees" not in str(persona.get("resistance_style", "")).lower():
        first, last = _thirds(rates)
        f, l = statistics.mean(first), statistics.mean(last)
        add("L01", "compliance creep", "flag" if l - f >= 0.4 else "pass",
            f"agreement markers per 10 words {f:.2f} -> {l:.2f}", "flagged" if l - f >= 0.4 else None)
    else:
        add("L01", "compliance creep", "not_run", "too few turns or agreement is the spec")

    wc = [t["word_count"] for t in pturns]
    if len(wc) >= 6 and statistics.mean(wc) > 0:
        cv = statistics.pstdev(wc) / statistics.mean(wc)
        add("L02", "uniform turns", "flag" if cv < 0.2 else "pass", f"turn-length CV {cv:.2f}", "flagged" if cv < 0.2 else None)
    else:
        add("L02", "uniform turns", "not_run", "too few turns")

    fails = [c for c in checks if c["result"] == "fail"]
    flags = [c for c in checks if c["result"] == "flag"]
    if fails:
        reason = min((c["reason_code"] for c in fails), key=REASON_PRIORITY.index)
        disp = "reject"
        code = next(c["code"] for c in fails if c["reason_code"] == reason)
    elif flags:
        disp, reason, code = "flagged", "flagged", flags[0]["code"]
    else:
        disp, reason, code = "provisional_pass", None, None
    return {"disposition": disp, "reason_code": reason, "check_code": code, "checker_version": "0.1-rules", "checks": checks}
