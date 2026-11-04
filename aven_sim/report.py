"""Batch report: pass rate by persona and reason code, terminations, cost, node endings."""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path


def load(out_dir: Path):
    recs = []
    with open(out_dir / "conversations.jsonl", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                recs.append(json.loads(line))
    return recs


def build_report(out_dir: Path) -> Path:
    recs = load(out_dir)
    meta = json.loads((out_dir / "run.json").read_text(encoding="utf-8")) if (out_dir / "run.json").exists() else {}
    n = len(recs)
    L = [f"# Simulator batch report - {meta.get('run_id', out_dir.name)}", "",
         "All conversations are **generated** (synthetic callers in the Aven sandbox). Figures describe the caller "
         "simulator, not Aven's coaching quality.", ""]
    if not n:
        L.append("No conversations recorded.")
    else:
        r0 = recs[0]
        L += ["| Item | Value |", "|---|---|",
              f"| Conversations | {n} of {meta.get('conversations_planned', n)} planned |",
              f"| Caller | {r0['caller_provider']} / {r0['caller_model']} (temp {r0['caller_temperature']}) |",
              f"| Aven | agent {r0['aven_agent_id']} version {r0['aven_flow_version']} (family: {r0['aven_model_family']}) |",
              f"| Standard / prompt | {r0['standard_version']} / {r0['prompt_version']} |",
              f"| Total cost | ${sum(r['cost_usd'] for r in recs):.4f} (mean ${sum(r['cost_usd'] for r in recs)/n:.4f} per conversation) |",
              f"| Wall clock | {meta.get('wall_clock_s', '?')} s |",
              f"| Halted | {meta.get('halted') or 'no'} |", ""]
        drafts = sorted({r["persona_id"] for r in recs if "not_clinically_approved" in str(r.get("persona_status"))})
        if drafts:
            L += [f"> **Personas not clinically approved:** {', '.join(drafts)}. Results are for testing the harness only "
                  "until the clinical mentor signs off.", ""]
        disp = Counter(r["acceptance"]["disposition"] for r in recs)
        passed = disp.get("provisional_pass", 0)
        L += ["## Acceptance (rule-based checks, Layers 1-2)", "",
              f"Provisional pass {passed}/{n} ({passed/n:.0%}), flagged {disp.get('flagged', 0)}, rejected {disp.get('reject', 0)}. "
              "Bands (Validity v1.2 s4): below 70% do not generate at volume; 70-90% normal; above 95% suspicious. "
              "Judge-based checks (I01, I03, I04, I05, full R01) are not in this demo.", "",
              "| Persona | Runs | Pass | Flag | Reject | Pass rate | Top reason |", "|---|---|---|---|---|---|---|"]
        by = defaultdict(list)
        for r in recs:
            by[r["persona_id"]].append(r)
        for pid in sorted(by):
            rs = by[pid]
            d = Counter(r["acceptance"]["disposition"] for r in rs)
            reasons = Counter(f"{r['acceptance']['reason_code']} ({r['acceptance']['check_code']})"
                              for r in rs if r["acceptance"]["reason_code"])
            top = reasons.most_common(1)[0][0] if reasons else "-"
            ctrl = " (control)" if rs[0]["tags"].get("control") else ""
            L.append(f"| {pid}{ctrl} | {len(rs)} | {d.get('provisional_pass', 0)} | {d.get('flagged', 0)} | "
                     f"{d.get('reject', 0)} | {d.get('provisional_pass', 0)/len(rs):.0%} | {top} |")
        L += ["", "### Check failures by code", "", "| Check | Fails/flags | Example |", "|---|---|---|"]
        cc, ex = Counter(), {}
        for r in recs:
            for c in r["acceptance"]["checks"]:
                if c["result"] in ("fail", "flag"):
                    cc[f"{c['code']} {c['name']}"] += 1
                    ex.setdefault(f"{c['code']} {c['name']}", f"{r['conversation_id']}: {c['detail'][:90]}")
        for k, v in cc.most_common():
            L.append(f"| {k} | {v} | {ex[k].replace('|', '/')} |")
        if not cc:
            L.append("| - | 0 | - |")
        L += ["", "## Terminations", "", "| Reason | Count |", "|---|---|"]
        for k, v in Counter(r["termination_reason"] for r in recs).most_common():
            L.append(f"| {k} | {v} |")
        L += ["", "## Where conversations ended (last Aven node) - recorded for the Scorer, not judged here", "",
              "| Persona | Last nodes | Mean caller turns | Tool errors |", "|---|---|---|---|"]
        for pid in sorted(by):
            rs = by[pid]
            last = Counter((r["node_path"][-2] if len(r["node_path"]) > 1 and r["node_path"][-1].lower().startswith("end")
                            else (r["node_path"][-1] if r["node_path"] else "-")) for r in rs)
            L.append(f"| {pid} | {', '.join(f'{k} x{v}' for k, v in last.most_common(3))} | "
                     f"{sum(r['caller_turn_count'] for r in rs)/len(rs):.1f} | {sum(len(r['tool_errors']) for r in rs)} |")
        errs = [r for r in recs if r["termination_reason"] == "error"]
        if errs:
            L += ["", "## Errors", ""] + [f"- {r['conversation_id']}: {str(r['error_detail'])[:200]}" for r in errs]
    path = out_dir / "report.md"
    path.write_text("\n".join(L) + "\n", encoding="utf-8")
    return path
