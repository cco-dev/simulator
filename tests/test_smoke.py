"""Smoke tests: provider request/response shapes, Retell client wiring, budget cap, kill switch.
Run:  python -m pytest -q
"""
import json
from pathlib import Path

import pytest
import yaml

from aven_sim import aven as A
from aven_sim import caller as C
from aven_sim.harness import run_suite

ROOT = Path(__file__).resolve().parent.parent


class FakeResp:
    def __init__(self, obj, code=200):
        self.status_code, self._o = code, obj
        self.text = json.dumps(obj)

    def json(self):
        return self._o


@pytest.mark.parametrize("provider,resp", [
    ("openai", {"choices": [{"message": {"content": '{"message": "hi there", "end": false}'}}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 10}}),
    ("anthropic", {"content": [{"type": "text", "text": '{"message": "hi there", "end": false}'}],
                   "usage": {"input_tokens": 1000, "output_tokens": 10}}),
    ("gemini", {"candidates": [{"content": {"parts": [{"text": '```json\n{"message": "hi there", "end": false}\n```'}]}}],
                "usageMetadata": {"promptTokenCount": 1000, "candidatesTokenCount": 10}}),
])
def test_providers(monkeypatch, provider, resp):
    monkeypatch.setenv({"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY"}[provider], "x")
    seen = {}

    def fake_post(url, headers, json, timeout):
        seen["url"], seen["body"] = url, json
        return FakeResp(resp)

    monkeypatch.setattr(C.requests, "post", fake_post)
    c = C.LLMCaller(provider, "m", seed=7)
    text, end = c.reply("SYSTEM", [{"role": "aven", "text": "Welcome"}, {"role": "aven", "text": "Name?"}])
    assert (text, end) == ("hi there", False)
    assert c.cost_usd > 0
    body = seen["body"]
    if provider == "openai":
        assert body["messages"][0]["role"] == "system" and body["seed"] == 7
        assert body["messages"][1]["content"] == "Welcome\nName?"  # consecutive Aven messages merged
    if provider == "anthropic":
        assert body["system"] == "SYSTEM" and body["messages"][0]["role"] == "user"
    if provider == "gemini":
        assert body["generationConfig"]["seed"] == 7


def test_retell_end_to_end_with_fake_api(monkeypatch, tmp_path):
    """Drive the real RetellAven client against an in-memory fake of the Retell endpoints."""
    monkeypatch.setenv("RETELL_API_KEY", "x")
    mock = A.MockAven(seed=1)
    calls = []

    def fake_request(method, url, json=None, timeout=None, headers=None):
        path = url.replace(A.BASE, "")
        calls.append((method, path))
        assert headers["Authorization"] == "Bearer x"
        if path == "/create-chat":
            assert json["agent_id"] == "agent_test"
            cid, msgs = mock.start()
            return FakeResp({"chat_id": cid, "message_with_tool_calls": msgs})
        if path == "/create-chat-completion":
            return FakeResp({"messages": mock.send(json["chat_id"], json["content"])})
        if path.startswith("/end-chat/"):
            return FakeResp({})
        if path.startswith("/get-chat/"):
            rec = mock.get(path.split("/")[-1])
            rec["chat_cost"] = {"combined_cost": 3.5}
            return FakeResp(rec)
        return FakeResp({"error": "nope"}, 404)

    monkeypatch.setattr(A.requests, "request", fake_request)
    cfg = yaml.safe_load((ROOT / "suites" / "mock.yaml").read_text())
    cfg.update(personas=["P04"], repeats=1, run_id="t_retell")
    cfg["aven"] = {"agent_id": "agent_test", "agent_version": "latest", "model_family": "test", "wait_for_analysis_s": 0}
    out = run_suite(cfg, tmp_path / "runs", log=lambda *_: None)
    rec = json.loads((out / "conversations.jsonl").read_text().splitlines()[0])
    assert rec["termination_reason"] in ("aven_closed", "loop_guard", "persona_end_state")
    assert rec["cost_breakdown"]["aven_usd"] == pytest.approx(0.035)
    assert ("POST", "/create-chat") in calls and any(p.startswith("/get-chat/") for _, p in calls)
    assert rec["node_path"][0] == "init_session"


def test_budget_cap_and_kill_switch(tmp_path):
    cfg = yaml.safe_load((ROOT / "suites" / "mock.yaml").read_text())
    cfg.update(run_id="t_cap", repeats=3, concurrency=1)
    cfg["budget"] = {"max_usd": 1.0, "est_usd_per_conversation": 0.0, "max_conversations": 5}
    out = run_suite(cfg, tmp_path / "runs", log=lambda *_: None)
    meta = json.loads((out / "run.json").read_text())
    assert meta["conversations_completed"] == 5 and "max_conversations" in meta["halted"]

    (tmp_path / "STOP").write_text("")
    cfg["run_id"] = "t_kill"
    out = run_suite(cfg, tmp_path / "runs", log=lambda *_: None)
    meta = json.loads((out / "run.json").read_text())
    assert meta["conversations_completed"] == 0 and "kill switch" in meta["halted"]


def test_large_batch_guard():
    cfg = yaml.safe_load((ROOT / "suites" / "demo.yaml").read_text())
    cfg["repeats"] = 5
    with pytest.raises(SystemExit):
        run_suite(cfg, ROOT / "runs_should_not_exist")


def test_caller_retries_empty_and_cut_off_replies(monkeypatch):
    """The 20 Nov run lost 7 personas to empty replies; P07's were cut off mid-JSON."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    replies = iter([
        {"content": [], "stop_reason": "max_tokens", "usage": {"input_tokens": 10, "output_tokens": 300}},
        {"content": [{"type": "text", "text": '{"message": "Ha, where do I even sta'}], "stop_reason": "max_tokens",
         "usage": {"input_tokens": 10, "output_tokens": 600}},
        {"content": [{"type": "text", "text": '{"message": "Ha, where do I even start.", "end": false}'}],
         "stop_reason": "end_turn", "usage": {"input_tokens": 10, "output_tokens": 20}},
    ])
    budgets = []

    def fake_post(url, headers, json, timeout):
        budgets.append(json["max_tokens"])
        return FakeResp(next(replies))

    monkeypatch.setattr(C.requests, "post", fake_post)
    c = C.LLMCaller("anthropic", "m", max_tokens=1500)
    assert c.reply("S", [{"role": "aven", "text": "hi"}]) == ("Ha, where do I even start.", False)
    assert budgets == [1500, 3000, 6000] and c.retries == 2


def test_caller_drops_rejected_temperature(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    calls = []

    def fake_post(url, headers, json, timeout):
        calls.append(dict(json))
        if "temperature" in json:
            return FakeResp({"type": "error", "error": {"message": "`temperature` is deprecated for this model."}}, 400)
        return FakeResp({"content": [{"type": "text", "text": '{"message": "ok", "end": false}'}],
                         "stop_reason": "end_turn", "usage": {}})

    monkeypatch.setattr(C.requests, "post", fake_post)
    c = C.LLMCaller("anthropic", "m", temperature=0.7)
    assert c.reply("S", [{"role": "aven", "text": "hi"}])[0] == "ok"
    assert c.temperature is None and "temperature" not in calls[-1]


def test_json_wrapper_never_reaches_aven():
    assert C.parse_reply('{"message": ') == ("", False)
    assert C.parse_reply('{"message": "cut off here') == ("cut off here", False)


def test_flow_version_zero_is_kept():
    from aven_sim.harness import _first_set
    assert _first_set(None, 0, "latest") == 0


def test_caller_told_not_to_leave():
    from aven_sim import personas as P
    std, _ = P.load_standard()
    p = P.load_persona("P01")
    for turn in (1, p["target_length"], p["target_length"] + 5):
        assert "Do not say you have to go" in P.build_system_prompt(p, std, turn, "persona", "aven")
