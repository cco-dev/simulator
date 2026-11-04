"""Aven side: Retell chat API client, plus an offline mock of Aven's flow for rehearsals."""
from __future__ import annotations

import os
import random
import time

import requests

BASE = "https://api.retellai.com"


class AvenError(RuntimeError):
    pass


def classify(m: dict) -> str:
    """Retell message_with_tool_calls entries come in a few shapes; sniff them like aven_text_chat.py."""
    if "new_node_name" in m:
        return "node"
    if "tool_call_id" in m and ("successful" in m or m.get("role") == "tool_call_result"):
        return "tool_result"
    if "name" in m and "arguments" in m:
        return "tool_call"
    if m.get("role") in ("agent", "user") and m.get("content"):
        return m["role"]
    return "other"


def is_end_signal(m: dict) -> bool:
    k = classify(m)
    if k == "node":
        n = str(m.get("new_node_name", "")).lower()
        return n in ("end call", "end_call", "end chat", "end_chat", "end") or n.startswith("end ")
    if k == "tool_call":
        return str(m.get("name", "")).lower() in ("end_call", "end_chat")
    return False


class RetellAven:
    family_note = "set aven.model_family in the suite file (CCO states it)"

    def __init__(self, agent_id: str, agent_version=None, dynamic_variables: dict | None = None):
        self.key = os.environ.get("RETELL_API_KEY", "").strip()
        if not self.key:
            raise SystemExit("RETELL_API_KEY is not set.")
        self.agent_id, self.agent_version = agent_id, agent_version
        self.dynvars = dynamic_variables or {}

    def _req(self, method, path, body=None, retries=4):
        delay = 2.0
        for attempt in range(retries + 1):
            try:
                r = requests.request(method, BASE + path, json=body, timeout=120,
                                     headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"})
            except requests.RequestException as e:
                if attempt == retries:
                    raise AvenError(f"{method} {path}: network error {e}") from e
            else:
                if r.status_code < 400:
                    return r.json() if r.text else {}
                if r.status_code not in (429, 500, 502, 503, 504) or attempt == retries:
                    raise AvenError(f"{method} {path}: HTTP {r.status_code} {r.text[:300]}")
            time.sleep(delay + random.random())
            delay *= 2

    def start(self) -> tuple[str, list[dict]]:
        body = {"agent_id": self.agent_id}
        if self.agent_version not in (None, "", "latest"):
            v = str(self.agent_version)
            body["agent_version"] = int(v) if v.isdigit() else v
        if self.dynvars:
            body["retell_llm_dynamic_variables"] = self.dynvars
        j = self._req("POST", "/create-chat", body)
        return j["chat_id"], j.get("message_with_tool_calls") or []

    def send(self, chat_id: str, text: str) -> list[dict]:
        j = self._req("POST", "/create-chat-completion", {"chat_id": chat_id, "content": text})
        return j.get("messages") or []

    def end(self, chat_id: str):
        try:
            self._req("PATCH", f"/end-chat/{chat_id}", retries=0)
        except AvenError as e:
            if "already" not in str(e).lower() and "ended" not in str(e).lower():
                print(f"    (end-chat: {e})")

    def get(self, chat_id: str, wait_for_analysis: int = 30) -> dict:
        rec = self._req("GET", f"/get-chat/{chat_id}")
        waited = 0
        while not rec.get("chat_analysis") and waited < wait_for_analysis:
            time.sleep(5)
            waited += 5
            rec = self._req("GET", f"/get-chat/{chat_id}")
        return rec


class MockAven:
    """A scripted imitation of Aven's node flow (based on the TC0047 transcript) - for rehearsal only."""

    FLOW = [
        ("engagement_open", "What's been going on in your life lately that made you reach out today?"),
        ("engagement_context", "What made now the moment you decided to get some help with this?"),
        ("focus_values_bridge", "What is it about this that matters most to you personally?"),
        ("evoke_change_talk", "What else would be better in your life if this were where you wanted it?"),
        ("evoke_importance_ruler", "On a scale of 0 to 10, how important is it to you to make a change here?"),
        ("evoke_importance_why", "What makes it that number and not, say, a two?"),
        ("evoke_confidence_ruler", "On a scale of 0 to 10, how confident are you that you could make a change, if you decided to?"),
        ("evoke_confidence_why", "What makes it that and not lower?"),
        ("evoke_summary", "So it matters to you and you have some reasons to believe you could. Where does that leave you?"),
        ("plan_set_goals", "Walk me through what that might look like on a usual day."),
        ("plan_obstacles", "What might get in the way?"),
        ("plan_specifics", "What specifically would you like to try, and when?"),
        ("plan_confirm", "So that's the plan as you've described it. Have I got it right?"),
    ]
    CLOSE = "It was good talking with you today. You can come back any time. Take good care of yourself. Bye for now."

    def __init__(self, seed=None, **_):
        self.rng = random.Random(seed)
        self.chats = {}

    def _tr(self, a, b):
        return {"former_node_name": a, "new_node_name": b, "transition_type": "normal"}

    def start(self):
        cid = f"mock_{self.rng.randrange(16**10):010x}"
        msgs = [self._tr("begin", "init_session"), self._tr("init_session", "Welcome Node"),
                {"role": "agent", "content": "Welcome. I'm Aven, your health coach. What would you like to be called?"}]
        self.chats[cid] = {"i": -1, "node": "Welcome Node", "log": list(msgs), "status": "ongoing", "obst": 0}
        return cid, msgs

    def send(self, cid, text):
        c = self.chats[cid]
        if c["status"] != "ongoing":
            raise AvenError("chat already ended")
        out = [{"role": "user", "content": text}]
        if c["i"] == -1:
            out += [self._tr("Welcome Node", "extract_name"),
                    {"name": "extract_dynamic_variables", "arguments": "{}", "tool_call_id": "t1"},
                    {"tool_call_id": "t1", "successful": True, "content": text}]
            c["node"] = "extract_name"
        # reflective loop at plan_obstacles, the stall from the brief's worked example
        if c["node"] == "plan_obstacles" and c["obst"] < 6 and self.rng.random() < 0.6:
            c["obst"] += 1
            if c["obst"] >= 5:
                out += [self._tr("plan_obstacles", "End Call"), {"role": "agent", "content": "Let's leave it there for today."},
                        {"name": "end_call", "arguments": "{\"reason\":\"loop_guard\"}", "tool_call_id": "t9"}]
                c["status"] = "ended"
                c["end_reason"] = "loop_guard"
            else:
                out.append({"role": "agent", "content": "So that time is really doing a job for you, and giving it up would feel like a real loss."})
        else:
            c["i"] += 1
            if c["i"] < len(self.FLOW):
                node, line = self.FLOW[c["i"]]
                out += [self._tr(c["node"], node), {"role": "agent", "content": line}]
                c["node"] = node
            else:
                out += [self._tr(c["node"], "closing"), {"role": "agent", "content": self.CLOSE},
                        self._tr("closing", "End Call"), {"name": "end_call", "arguments": "{}", "tool_call_id": "t8"}]
                c["status"] = "ended"
                c["end_reason"] = "agent_hangup"
        c["log"] += out
        return [m for m in out if m.get("role") != "user"]

    def end(self, cid):
        self.chats[cid]["status"] = "ended"

    def get(self, cid, wait_for_analysis=0):
        c = self.chats[cid]
        return {"chat_id": cid, "agent_id": "mock_agent", "version": 0, "chat_status": "ended",
                "chat_cost": {"combined_cost": 0}, "message_with_tool_calls": c["log"],
                "chat_analysis": {"chat_summary": "(mock Aven - no analysis)", "chat_successful": c.get("end_reason") == "agent_hangup"},
                "collected_dynamic_variables": {"current_node": c["node"]}}
