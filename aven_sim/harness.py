"""Generation harness (D3): persona -> caller model <-> Aven, recorded as D4 traces."""
from __future__ import annotations

import json
import re
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

from . import personas as P
from .aven import AvenError, MockAven, RetellAven, classify, is_end_signal
from .caller import CallerError, LLMCaller, MockCaller
from .checks import run_checks
from .trace import dump_jsonl, write_stc

INTAKE_NODES = {"begin", "init_session", "welcome node", "extract_name", "save new user data", "save_new_user_data"}


def _first_set(*vals):
    """First value that is not None. Plain `or` would skip a real version 0."""
    return next((v for v in vals if v is not None), None)


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Budget:
    def __init__(self, max_usd: float, est_conv_usd: float, max_conversations: int, stop_file: Path):
        self.max_usd, self.est, self.max_conv = max_usd, est_conv_usd, max_conversations
        self.spent, self.started, self.stop_file = 0.0, 0, stop_file
        self.lock = threading.Lock()
        self.halted = None

    def may_start(self) -> bool:
        with self.lock:
            if self.stop_file.exists():
                self.halted = self.halted or f"kill switch ({self.stop_file.name} present)"
            elif self.started >= self.max_conv:
                self.halted = self.halted or f"max_conversations {self.max_conv} reached"
            elif self.spent + self.est * 1 > self.max_usd:
                self.halted = self.halted or f"budget cap ${self.max_usd:.2f} (spent ${self.spent:.2f})"
            if self.halted:
                return False
            self.started += 1
            return True

    def ok_mid(self, conv_spent: float) -> str | None:
        if self.stop_file.exists():
            return "kill switch"
        if self.spent + conv_spent > self.max_usd:
            return "budget cap"
        return None

    def add(self, usd):
        with self.lock:
            self.spent += usd


def make_caller(cfg, seed):
    c = cfg["caller"]
    if c["provider"] == "mock":
        return MockCaller(seed=seed)
    # 1000 is a floor: older suite files said 300, which left no room and caused empty replies
    return LLMCaller(c["provider"], c["model"], c.get("temperature", 0.7), seed, c.get("price_per_mtok"),
                     max(int(c.get("max_tokens") or 1500), 1000))


def make_aven(cfg, seed):
    a = cfg["aven"]
    if a.get("mock"):
        return MockAven(seed=seed)
    return RetellAven(a["agent_id"], a.get("agent_version"), a.get("dynamic_variables"))


def _live(cfg, persona, who, text, extra=""):
    if cfg.get("live", True):
        t = " ".join(str(text).split())
        try:  # progress output must never break a run
            print(f"  [{persona['persona_id']}] {who}{extra}: {t[:160]}{'...' if len(t) > 160 else ''}", flush=True)
        except (OSError, UnicodeEncodeError):
            pass


def run_conversation(cfg, persona, standard, std_version, seed, run_id, out_dir, budget, lock, idx):
    caller = make_caller(cfg, seed)
    aven = make_aven(cfg, seed)
    cap = cfg.get("turn_cap", 40)
    conv_id = f"c_{run_id}_{persona['persona_id']}_{idx:03d}_s{seed}"
    turns, events = [], []
    node = "begin"
    termination, err_detail = None, None
    persona_turn = 0
    history = []
    chat_id = None
    t_start = time.time()

    def take(msgs, latency_ms=None):
        nonlocal node
        ended, loop = False, False
        first_agent = True
        for m in msgs:
            k = classify(m)
            if k == "node":
                events.append({"before_turn": len(turns), "type": "node", "from": m.get("former_node_name"),
                               "to": m.get("new_node_name"), "transition_type": m.get("transition_type"), "timestamp": now_iso()})
                node = m.get("new_node_name") or node
            elif k == "tool_call":
                events.append({"before_turn": len(turns), "type": "tool_call", "name": m.get("name"),
                               "arguments": m.get("arguments"), "timestamp": now_iso()})
                if "loop" in str(m.get("arguments", "")).lower():
                    loop = True
            elif k == "tool_result":
                events.append({"before_turn": len(turns), "type": "tool_result", "content": m.get("content"),
                               "successful": m.get("successful", True), "timestamp": now_iso()})
            elif k == "agent":
                turns.append({"turn_index": len(turns), "speaker": "aven", "text": m["content"], "active_node": node,
                              "transition_fired": events[-1]["to"] if events and events[-1]["type"] == "node" else None,
                              "timestamp": now_iso(), "latency_ms": latency_ms if first_agent else None})
                history.append({"role": "aven", "text": m["content"]})
                _live(cfg, persona, "Aven", m["content"], f" ({node})")
                first_agent = False
            if is_end_signal(m):
                ended = True
            if "loop" in str(m.get("new_node_name", "")).lower():
                loop = True
        return ended, loop

    def caller_turn(text, phase, harness=False, latency_ms=None):
        nonlocal persona_turn
        row = P.intent_for_turn(persona, persona_turn) if phase == "persona" else None
        turns.append({"turn_index": len(turns), "speaker": "caller", "text": text, "active_node": node,
                      "transition_fired": None, "timestamp": now_iso(), "latency_ms": latency_ms,
                      "phase": phase, "harness_generated": harness,
                      "persona_turn": persona_turn if phase == "persona" else None,
                      "declared_talk_type": row["talk_type"] if row else None,
                      "disruptor_scheduled": P.disruptor_for_turn(persona, persona_turn) if phase == "persona" else None,
                      "word_count": len(text.split())})
        history.append({"role": "caller", "text": text})
        _live(cfg, persona, "Caller", text, f" (turn {persona_turn})" if phase == "persona" else f" ({phase})")

    _live(cfg, persona, "harness", "starting chat with Aven...")
    try:
        chat_id, opening = aven.start()
        ended, loop = take(opening)
        if not any(t["speaker"] == "aven" for t in turns):
            caller_turn(cfg.get("opener", "hi"), "intake", harness=True)
            t0 = time.time()
            ended, loop = take(aven.send(chat_id, cfg.get("opener", "hi")), int((time.time() - t0) * 1000))
        while not termination:
            if ended:
                termination = "loop_guard" if loop else "aven_closed"
                break
            last_aven = next((t["text"].lower() for t in reversed(turns) if t["speaker"] == "aven"), "")
            intake = persona_turn == 0 and (node.lower() in INTAKE_NODES or "called" in last_aven or "your name" in last_aven)
            phase = "intake" if intake else "persona"
            if phase == "persona":
                persona_turn += 1
            system = P.build_system_prompt(persona, standard, persona_turn, phase, cfg.get("end_policy", "aven"))
            t0 = time.time()
            text, end = caller.reply(system, history)
            if not text:
                text, end = caller.reply(system, history)
            if not text:
                raise CallerError("caller returned an empty message twice")
            caller_turn(text, phase, latency_ms=int((time.time() - t0) * 1000))
            why = budget.ok_mid(caller.cost_usd)
            if why:
                termination, err_detail = "error", f"halted mid-conversation: {why}"
                break
            t0 = time.time()
            ended, loop = take(aven.send(chat_id, text), int((time.time() - t0) * 1000))
            closing = node.lower() in ("closing", "end call", "end_call") or bool(
                re.search(r"\b(bye|goodbye|take (good )?care)\b", last_aven))
            if end and (cfg.get("end_policy", "aven") == "persona" or closing):
                termination = "persona_end_state"
            elif end:
                events.append({"before_turn": len(turns), "type": "note", "timestamp": now_iso(),
                               "content": "caller asked to end; ignored (end_policy=aven: Aven decides when to close)"})
            if termination:
                pass
            elif persona_turn >= cap:
                termination = "turn_cap"
    except (AvenError, CallerError, KeyError, ValueError) as e:
        termination, err_detail = "error", f"{type(e).__name__}: {e}"
    except Exception as e:  # keep the batch alive; record the failure
        termination, err_detail = "error", f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=3)}"

    raw = None
    if chat_id:
        _live(cfg, persona, "harness", f"conversation over ({termination}); fetching Retell's record and analysis "
              f"(up to {cfg['aven'].get('wait_for_analysis_s', 30)}s)...")
        try:
            aven.end(chat_id)
            raw = aven.get(chat_id, cfg["aven"].get("wait_for_analysis_s", 30))
        except Exception as e:
            err_detail = (err_detail or "") + f" | get-chat failed: {e}"

    aven_cost = 0.0
    if raw and isinstance(raw.get("chat_cost"), dict):
        cc = raw["chat_cost"].get("combined_cost") or 0
        aven_cost = float(cc) / 100.0  # Retell reports cents (verify against the dashboard)
    total = caller.cost_usd + aven_cost
    budget.add(total)

    a = cfg["aven"]
    rec = {
        "conversation_id": conv_id, "chat_id": chat_id, "persona_id": persona["persona_id"],
        "persona_short_name": persona.get("short_name"), "persona_file": persona["_source_file"],
        "spec_version": persona["spec_version"], "persona_status": persona.get("status"),
        "persona_schema": persona.get("schema_version"), "declared_ruler_values": persona.get("ruler_values") or {},
        "ground_truth": persona.get("ground_truth"), "variant_id": persona["variant_id"], "variant_version": "1",
        "depth": 0, "attributes": {}, "tags": P.tags(persona),
        "declared_end_state": persona.get("end_state"), "declared_turn_intent": persona["turn_intent"],
        "declared_disruptors": persona["disruptors"], "target_length": persona["target_length"],
        "standard_version": std_version, "prompt_version": P.PROMPT_VERSION, "prompt_hash": P.prompt_hash(persona, standard),
        "caller_provider": cfg["caller"]["provider"], "caller_model": getattr(caller, "model", None),
        "caller_family": getattr(caller, "family", None), "caller_temperature": caller.temperature,
        "caller_tokens": caller.tokens, "caller_retries": getattr(caller, "retries", 0), "aven_agent_id": (raw or {}).get("agent_id") or a.get("agent_id", "mock"),
        "aven_flow_version": _first_set((raw or {}).get("version"), (raw or {}).get("agent_version"), a.get("agent_version"), "latest"),
        "aven_conversation_flow": cfg.get("_flow_info"),
        "end_policy": cfg.get("end_policy", "aven"),
        "aven_model_family": a.get("model_family", "unknown"), "seed": seed, "run_id": run_id,
        "run_timestamp": now_iso(), "provenance": "generated", "termination_reason": termination,
        "error_detail": err_detail, "turn_count": len(turns),
        "caller_turn_count": sum(1 for t in turns if t["speaker"] == "caller"),
        "persona_turns_reached": persona_turn, "duration_s": round(time.time() - t_start, 1),
        "cost_usd": round(total, 5), "cost_breakdown": {"caller_usd": round(caller.cost_usd, 5), "aven_usd": round(aven_cost, 5)},
        "node_path": [e["to"] for e in events if e["type"] == "node"],
        "tool_errors": [e for e in events if e["type"] == "tool_result" and (e.get("successful") is False or "error" in str(e.get("content", "")).lower()[:80])],
        "retell_analysis": (raw or {}).get("chat_analysis"),
        "turns": turns, "events": events,
    }
    rec["acceptance"] = run_checks(rec, persona)
    dump_jsonl(rec, out_dir / "conversations.jsonl", lock)
    write_stc(rec, raw, out_dir / "transcripts" / f"{conv_id}.txt")
    if raw:
        with open(out_dir / "raw" / f"{conv_id}.json", "w", encoding="utf-8") as f:
            json.dump(raw, f, indent=2, ensure_ascii=False)
    return rec


def run_suite(cfg: dict, out_root: Path, log=print) -> Path:
    run_id = cfg.get("run_id") or datetime.now().strftime("r%m%d_%H%M%S")
    n_jobs = cfg.get("repeats", 1) * len(cfg["personas"])
    if not cfg["aven"].get("mock") and n_jobs > 10 and not cfg.get("confirm_large_batch"):
        raise SystemExit("More than 10 conversations against Aven: demonstrate the budget cap and kill switch first, "
                         "then set confirm_large_batch: true in the suite file.")
    out_dir = out_root / run_id
    (out_dir / "transcripts").mkdir(parents=True, exist_ok=True)
    (out_dir / "raw").mkdir(exist_ok=True)
    standard, std_version = P.load_standard()
    personas = [P.load_persona(pid) for pid in cfg["personas"]]
    b = cfg.get("budget", {})
    budget = Budget(b.get("max_usd", 5.0), b.get("est_usd_per_conversation", 0.10),
                    b.get("max_conversations", 50), out_root.parent / "STOP")
    lock = threading.Lock()
    base_seed = cfg.get("seed", 1000)
    jobs = []
    for r in range(cfg.get("repeats", 1)):
        for p in personas:
            jobs.append((p, base_seed + r, len(jobs)))
    if not cfg["aven"].get("mock"):
        try:
            ra = RetellAven(cfg["aven"]["agent_id"], cfg["aven"].get("agent_version"))
            ag = ra._req("GET", f"/get-chat-agent/{cfg['aven']['agent_id']}", retries=1)
            eng = ag.get("response_engine") or {}
            cfg["_flow_info"] = {"agent_version": ag.get("version"), "conversation_flow_id": eng.get("conversation_flow_id"),
                                 "conversation_flow_version": eng.get("version")}
        except Exception as e:  # recording only; never block a run on it
            cfg["_flow_info"] = {"error": str(e)[:200]}
    log(f"Run {run_id}: {len(jobs)} conversations, {len(personas)} personas, caller={cfg['caller']['provider']}, "
        f"aven={'MOCK' if cfg['aven'].get('mock') else cfg['aven']['agent_id']}, cap ${budget.max_usd:.2f}")
    log(f"Kill switch: create a file named STOP in {out_root.parent} to stop new conversations.")
    t0 = time.time()
    recs = []

    def job(p, seed, idx):
        if not budget.may_start():
            return None
        rec = run_conversation(cfg, p, standard, std_version, seed, run_id, out_dir, budget, lock, idx)
        acc = rec["acceptance"]
        log(f"  {rec['conversation_id']}: {rec['termination_reason']}, {rec['caller_turn_count']} caller turns, "
            f"{acc['disposition']}{' (' + acc['reason_code'] + ' ' + acc['check_code'] + ')' if acc['reason_code'] else ''}, "
            f"${rec['cost_usd']:.4f}")
        return rec

    with ThreadPoolExecutor(max_workers=max(1, cfg.get("concurrency", 2))) as ex:
        for fut in as_completed([ex.submit(job, *j) for j in jobs]):
            r = fut.result()
            if r:
                recs.append(r)
    meta = {"run_id": run_id, "suite": cfg, "personas": [p["persona_id"] for p in personas],
            "conversations_planned": len(jobs), "conversations_completed": len(recs),
            "halted": budget.halted, "total_cost_usd": round(budget.spent, 4),
            "wall_clock_s": round(time.time() - t0, 1), "standard_version": std_version,
            "prompt_version": P.PROMPT_VERSION, "finished": now_iso()}
    (out_dir / "run.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    if budget.halted:
        log(f"HALTED: {budget.halted}")
    return out_dir
