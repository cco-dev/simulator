"""Export Aven's conversation flow (node graph) from Retell with the sandbox API key.

    python -m aven_sim flow agent_xxx            -> flow/<flow_id>_v<version>.json, .md and .mmd

The .md lists every node with its type, prompt (first lines) and each outgoing transition with its
condition. The .mmd is a Mermaid diagram of the whole graph. The flow is CCO's: keep the files in
CCO-owned places (the CCO repo or SharePoint), not in personal or public storage.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import requests

BASE = "https://api.retellai.com"


def _get(path: str) -> dict:
    key = os.environ.get("RETELL_API_KEY", "").strip()
    if not key:
        raise SystemExit("RETELL_API_KEY is not set.")
    r = requests.get(BASE + path, headers={"Authorization": f"Bearer {key}"}, timeout=60)
    if r.status_code >= 400:
        raise SystemExit(f"GET {path} failed: HTTP {r.status_code} {r.text[:300]}")
    return r.json()


def _edges(node: dict) -> list[tuple[str, dict]]:
    """All outgoing edges of a node, whatever the field is called (edges, else_edge, always_edge ...)."""
    out = []
    for k, v in node.items():
        if k.endswith("edges") and isinstance(v, list):
            out += [(k, e) for e in v if isinstance(e, dict)]
        elif k.endswith("edge") and isinstance(v, dict):
            out.append((k, v))
    return out


def _condition(kind: str, edge: dict) -> str:
    tc = edge.get("transition_condition") or {}
    if tc.get("type") == "equation":
        parts = []
        for eq in tc.get("equations") or []:
            parts.append(f"{eq.get('left', '')} {eq.get('operator', '')} {eq.get('right', '')}".strip())
        return f" {tc.get('operator', '&&')} ".join(parts) or "equation"
    if tc.get("type") == "prompt":
        return " ".join(str(tc.get("prompt", "")).split())
    if kind != "edges":
        return kind.replace("_", " ")  # else_edge -> "else edge", always_edge -> "always edge"
    return "(no condition)"


def _node_text(node: dict) -> str:
    ins = node.get("instruction") or {}
    txt = ins.get("text") if isinstance(ins, dict) else ins
    return str(txt or node.get("code") or "").strip()


def _mermaid_id(nid: str) -> str:
    return "n_" + re.sub(r"\W", "_", nid)


def export(agent_id: str, out_root: Path, version=None) -> Path:
    # Aven's sandbox agent is a chat agent; voice agents live under /get-agent. Try chat first.
    try:
        agent = _get(f"/get-chat-agent/{agent_id}")
    except SystemExit as chat_err:
        try:
            agent = _get(f"/get-agent/{agent_id}")
        except SystemExit:
            raise chat_err
    eng = agent.get("response_engine") or {}
    flow_id = eng.get("conversation_flow_id")
    if not flow_id:
        raise SystemExit(f"Agent {agent_id} has no conversation_flow_id (response_engine: {eng})")
    q = f"?version={version}" if version is not None else ""
    flow = _get(f"/get-conversation-flow/{flow_id}{q}")
    v = flow.get("version", "x")
    out_root.mkdir(parents=True, exist_ok=True)
    stem = out_root / f"{flow_id}_v{v}"
    stem.with_suffix(".json").write_text(json.dumps(flow, indent=2, ensure_ascii=False), encoding="utf-8")

    nodes = flow.get("nodes") or []
    names = {n.get("id"): n.get("name") or n.get("id") for n in nodes}
    start = flow.get("start_node_id")

    md = [f"# Aven conversation flow {flow_id} v{v}", "",
          f"Agent: {agent_id} (agent version {agent.get('version')}). Start node: {names.get(start, start)}. "
          f"{len(nodes)} nodes.", ""]
    mm = ["flowchart TD"]
    for n in nodes:
        nid, name, typ = n.get("id"), names.get(n.get("id")), n.get("type", "?")
        md += [f"## {name}", f"type: `{typ}`" + (" (start)" if nid == start else ""), ""]
        g = n.get("global_node_setting")
        if isinstance(g, dict) and g:
            cond = " ".join(str(g.get("condition") or g).split())
            md += [f"**Global node** - can fire from any node when: {cond}", ""]
            mm.append(f'  GLOBAL(("any node")) -. "global" .-> {_mermaid_id(nid)}')
        text = _node_text(n)
        if text:
            first = [ln for ln in text.splitlines() if ln.strip()][:6]
            md += ["> " + ln for ln in first] + [""]
        shape = ("{{", "}}") if typ == "branch" else (("[[", "]]") if typ in ("function", "code", "extract_dynamic_variables")
                                                       else (("([", "])") if typ == "end" else ("[", "]")))
        mm.append(f'  {_mermaid_id(nid)}{shape[0]}"{name}"{shape[1]}')
        edges = _edges(n)
        if edges:
            md.append("| Goes to | When |")
            md.append("|---|---|")
        for kind, e in edges:
            dest = e.get("destination_node_id")
            cond = _condition(kind, e)
            md.append(f"| {names.get(dest, dest)} | {cond.replace('|', '/')} |")
            label = cond if len(cond) <= 40 else cond[:37] + "..."
            label = label.replace('"', "'")
            if dest:
                mm.append(f'  {_mermaid_id(nid)} -- "{label}" --> {_mermaid_id(dest)}')
        md.append("")
    stem.with_suffix(".md").write_text("\n".join(md) + "\n", encoding="utf-8")
    stem.with_suffix(".mmd").write_text("\n".join(mm) + "\n", encoding="utf-8")
    return stem
