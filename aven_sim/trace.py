"""D4 record: schema validation and STC-style transcript writer."""
from __future__ import annotations

import json

CONV_REQUIRED = [
    "conversation_id", "persona_id", "spec_version", "variant_id", "depth", "attributes", "tags",
    "declared_end_state", "declared_turn_intent", "standard_version", "prompt_version", "prompt_hash",
    "caller_provider", "caller_model", "caller_temperature", "aven_agent_id", "aven_flow_version",
    "aven_model_family", "seed", "run_id", "run_timestamp", "provenance", "termination_reason",
    "turn_count", "caller_turn_count", "cost_usd", "turns", "events", "chat_id",
]
TURN_REQUIRED = ["turn_index", "speaker", "text", "active_node", "timestamp"]
TERMINATIONS = {"persona_end_state", "aven_closed", "turn_cap", "loop_guard", "error"}


def validate(rec: dict) -> list[str]:
    errs = [f"missing {k}" for k in CONV_REQUIRED if k not in rec]
    if rec.get("termination_reason") not in TERMINATIONS:
        errs.append(f"bad termination_reason {rec.get('termination_reason')!r}")
    if rec.get("provenance") != "generated":
        errs.append("provenance must be 'generated'")
    for t in rec.get("turns", []):
        for k in TURN_REQUIRED:
            if k not in t:
                errs.append(f"turn {t.get('turn_index')}: missing {k}")
        if t.get("speaker") not in ("aven", "caller"):
            errs.append(f"turn {t.get('turn_index')}: bad speaker")
        if t.get("speaker") == "aven" and not t.get("active_node"):
            errs.append(f"turn {t.get('turn_index')}: aven turn without active_node (trace gap H-01)")
    return errs


def write_stc(rec: dict, raw: dict | None, path):
    L = []
    bar = "=" * 74
    L += [f"SIMULATED TEXT TEST - {rec['conversation_id']}", "PROVENANCE: generated (synthetic caller, not a real member)", bar,
          "CONVERSATION DETAILS", bar,
          f"Persona: {rec['persona_id']} ({rec.get('persona_short_name', '')}) spec v{rec['spec_version']} depth {rec['depth']}",
          f"Caller: {rec['caller_provider']} / {rec['caller_model']} temp {rec['caller_temperature']} seed {rec['seed']}",
          f"Aven agent: {rec['aven_agent_id']} version {rec['aven_flow_version']}   Chat ID: {rec['chat_id']}",
          f"Prompt: standard {rec['standard_version']} prompt {rec['prompt_version']} ({rec['prompt_hash']})",
          f"Termination: {rec['termination_reason']}   Caller turns: {rec['caller_turn_count']}   Cost: ${rec['cost_usd']:.4f}",
          f"Run: {rec['run_id']}  {rec['run_timestamp']}", ""]
    chk = rec.get("acceptance") or {}
    if chk:
        L += [bar, "ACCEPTANCE (caller validity)", bar, f"Disposition: {chk['disposition']}   Reason: {chk['reason_code']}"]
        for c in chk["checks"]:
            if c["result"] != "pass":
                L.append(f"  {c['code']} {c['name']}: {c['result'].upper()} - {c['detail']}")
        L.append("")
    L += [bar, "TRANSCRIPT", bar]
    ev_by_turn = {}
    for e in rec["events"]:
        ev_by_turn.setdefault(e["before_turn"], []).append(e)
    for t in rec["turns"]:
        for e in ev_by_turn.get(t["turn_index"], []):
            L.append(_fmt_event(e))
        if t["speaker"] == "aven":
            L += [f"Agent  [{t['active_node']}]", t["text"], ""]
        else:
            tag = "harness opener" if t.get("harness_generated") else (
                f"intake" if t.get("phase") == "intake" else f"persona turn {t['persona_turn']} - declared {t['declared_talk_type']}")
            L += [f"User  ({tag}, {t['word_count']} words)", t["text"], ""]
    for e in ev_by_turn.get(len(rec["turns"]), []):
        L.append(_fmt_event(e))
    if raw:
        an = raw.get("chat_analysis") or {}
        L += ["", bar, "POST-CHAT ANALYSIS (from Retell)", bar]
        for k, v in an.items():
            if k != "custom_analysis_data":
                L.append(f"{k}: {v}")
        for k, v in (an.get("custom_analysis_data") or {}).items():
            L.append(f"{k}: {v}")
        L += ["", bar, "DATA - Extracted Dynamic Variables", bar]
        for k, v in sorted((raw.get("collected_dynamic_variables") or {}).items()):
            L.append(f"{k}: {v}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")


def _fmt_event(e):
    if e["type"] == "node":
        return f"  [node {e.get('from')} -> {e.get('to')} ({e.get('transition_type')})]"
    if e["type"] == "tool_call":
        return f"  [tool call {e.get('name')} {str(e.get('arguments', ''))[:200]}]"
    if e["type"] == "tool_result":
        flag = "" if e.get("successful", True) else " FAILED"
        return f"  [tool result{flag}: {str(e.get('content', ''))[:200]}]"
    if e["type"] == "note":
        return f"  [harness: {e.get('content')}]"
    return f"  [{e['type']}]"


def dump_jsonl(rec: dict, path, lock):
    line = json.dumps(rec, ensure_ascii=False)
    with lock:
        with open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
