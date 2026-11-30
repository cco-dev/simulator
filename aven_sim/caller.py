"""Caller model: plays the synthetic employee. Pluggable provider, plain HTTP (no SDKs needed)."""
from __future__ import annotations

import json
import os
import random
import re
import time

import requests

# Rough USD per 1M tokens (input, output). Edit in the suite file under caller.price_per_mtok.
DEFAULT_PRICE = (1.0, 4.0)


class CallerError(RuntimeError):
    pass


def _post(url, headers, body, retries=4):
    delay = 2.0
    for attempt in range(retries + 1):
        try:
            r = requests.post(url, headers=headers, json=body, timeout=90)
        except requests.RequestException as e:
            if attempt == retries:
                raise CallerError(f"network error: {e}") from e
        else:
            if r.status_code < 400:
                return r.json()
            if r.status_code not in (429, 500, 502, 503, 504, 529) or attempt == retries:
                raise CallerError(f"HTTP {r.status_code}: {r.text[:300]}")
        time.sleep(delay + random.random())
        delay *= 2


def parse_reply(text: str) -> tuple[str, bool]:
    """Accept {"message":..,"end":..}; tolerate code fences, plain text and JSON cut off mid-message.

    Never returns a JSON wrapper: if the reply can't be read, the message comes back empty so the
    harness retries, rather than sending '{"message": ...' to Aven.
    """
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())
    m = re.search(r"\{.*\}", t, re.S)
    if m:
        try:
            obj = json.loads(m.group(0))
            return str(obj.get("message", "")).strip(), bool(obj.get("end", False))
        except json.JSONDecodeError:
            pass
    # cut off before the closing brace: recover the message text that did arrive
    mm = re.search(r'"message"\s*:\s*"((?:[^"\\]|\\.)*)', t, re.S)
    if mm:
        try:
            msg = json.loads('"' + mm.group(1).rstrip("\\") + '"')
        except json.JSONDecodeError:
            msg = mm.group(1)
        end = bool(re.search(r'"end"\s*:\s*true', t))
        return msg.strip(), end
    if t.lstrip().startswith("{"):
        return "", False
    return t.strip().strip('"'), False


class LLMCaller:
    """history: list of {"role": "aven"|"caller", "text": str}"""

    def __init__(self, provider: str, model: str, temperature: float | None = 0.7, seed: int | None = None,
                 price_per_mtok=None, max_tokens: int = 1500):
        self.provider, self.model = provider.lower(), model
        self.temperature, self.seed, self.max_tokens = temperature, seed, max_tokens
        self.price = tuple(price_per_mtok or DEFAULT_PRICE)
        self.cost_usd = 0.0
        self.tokens = {"in": 0, "out": 0}
        self.last_stop = None
        self.retries = 0
        env = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY"}
        if self.provider not in env:
            raise ValueError(f"Unknown caller provider {provider!r}; use openai, anthropic, gemini or mock")
        self.key = os.environ.get(env[self.provider], "").strip()
        if not self.key:
            raise SystemExit(f"{env[self.provider]} is not set (needed for caller provider {self.provider}).")

    @property
    def family(self):
        return self.provider

    def _account(self, tin, tout):
        self.tokens["in"] += tin
        self.tokens["out"] += tout
        self.cost_usd += tin / 1e6 * self.price[0] + tout / 1e6 * self.price[1]

    def reply(self, system: str, history: list[dict]) -> tuple[str, bool]:
        # From the caller model's point of view Aven is the "user" and the caller is the "assistant".
        msgs = [{"role": "user" if h["role"] == "aven" else "assistant", "content": h["text"]} for h in history]
        if not msgs or msgs[0]["role"] != "user":
            msgs.insert(0, {"role": "user", "content": "(The chat window is open. Aven has not said anything yet.)"})
        # merge consecutive same-role messages (Aven can send several in a row)
        merged = []
        for m in msgs:
            if merged and merged[-1]["role"] == m["role"]:
                merged[-1]["content"] += "\n" + m["content"]
            else:
                merged.append(dict(m))
        call = getattr(self, f"_{self.provider}")
        budget = self.max_tokens
        for attempt in range(3):
            text, end = parse_reply(call(system, merged, budget))
            cut_off = str(self.last_stop).lower() in ("max_tokens", "length", "max_tokens_reached")
            if text and (not cut_off or attempt == 2):
                return text, end
            # empty, unreadable or cut off mid-sentence: the output limit ran out. Retry with more room.
            self.retries += 1
            budget = min(budget * 2, 8000)
        raise CallerError(f"caller returned no usable message after 3 attempts (last stop reason: {self.last_stop})")

    def _openai(self, system, msgs, max_tokens):
        body = {"model": self.model, "messages": [{"role": "system", "content": system}] + msgs,
                "max_completion_tokens": max_tokens, "response_format": {"type": "json_object"}}
        if self.temperature is not None:
            body["temperature"] = self.temperature
        if self.seed is not None:
            body["seed"] = self.seed
        j = _post("https://api.openai.com/v1/chat/completions",
                  {"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"}, body)
        u = j.get("usage", {})
        self._account(u.get("prompt_tokens", 0), u.get("completion_tokens", 0))
        self.last_stop = j["choices"][0].get("finish_reason")
        return j["choices"][0]["message"].get("content") or ""

    def _anthropic(self, system, msgs, max_tokens):
        body = {"model": self.model, "system": system, "messages": msgs, "max_tokens": max_tokens}
        if self.temperature is not None:
            body["temperature"] = self.temperature
        hdr = {"x-api-key": self.key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
        try:
            j = _post("https://api.anthropic.com/v1/messages", hdr, body)
        except CallerError as e:
            if "temperature" not in str(e) or "temperature" not in body:
                raise
            # some models reject a temperature setting: drop it for the rest of the run, and record that
            self.temperature = None
            body.pop("temperature")
            j = _post("https://api.anthropic.com/v1/messages", hdr, body)
        self.last_stop = j.get("stop_reason")
        u = j.get("usage", {})
        self._account(u.get("input_tokens", 0), u.get("output_tokens", 0))
        return "".join(b.get("text", "") for b in j.get("content", []) if b.get("type") == "text")

    def _gemini(self, system, msgs, max_tokens):
        contents = [{"role": "user" if m["role"] == "user" else "model", "parts": [{"text": m["content"]}]} for m in msgs]
        gen = {"maxOutputTokens": max_tokens, "responseMimeType": "application/json"}
        if self.temperature is not None:
            gen["temperature"] = self.temperature
        if self.seed is not None:
            gen["seed"] = self.seed
        body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": contents, "generationConfig": gen}
        j = _post(f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
                  {"x-goog-api-key": self.key, "Content-Type": "application/json"}, body)
        u = j.get("usageMetadata", {})
        self._account(u.get("promptTokenCount", 0), u.get("candidatesTokenCount", 0))
        self.last_stop = j["candidates"][0].get("finishReason")
        parts = j["candidates"][0].get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in parts)


class MockCaller:
    """Offline stand-in for rehearsals and tests. Reads the RIGHT NOW block of the prompt."""

    LINES = {
        "neutral": ["it's been about the same really", "not sure, just how it is", "work, home, the usual",
                    "I mean it's fine most days", "hard to say honestly"],
        "change": ["I'd like to feel less wiped out by the afternoon", "I know I'd be nicer at home if I slept more",
                   "it would help to have a bit more energy for the kids"],
        "change_qualified": ["maybe I could try one night a week, not promising", "I guess I could look at it, small"],
        "change_mobilizing": ["I'll walk at lunch Monday and Wednesday, twenty minutes", "I'm going to put it in my calendar tonight"],
        "sustain": ["those late hours are the only time that's mine though", "it's not really something I can change right now"],
        "neutral_or_change": ["maybe. not sure", "could be, I guess"],
    }

    family = "mock"
    model = "mock-caller"

    def __init__(self, seed: int | None = None, **_):
        self.rng = random.Random(seed)
        self.cost_usd = 0.0
        self.tokens = {"in": 0, "out": 0}
        self.temperature, self.seed = 0.0, seed

    def reply(self, system: str, history: list[dict]) -> tuple[str, bool]:
        last = history[-1]["text"].lower() if history else ""
        name = re.search(r"First name: (\w+)", system).group(1)
        if "called" in last or "your name" in last:
            return name, False
        if "0 to 10" in last or "scale of" in last:
            return str(self.rng.choice([5, 6, 7])), False
        if any(w in last for w in ("bye", "take good care", "goodbye")):
            return "ok thanks, bye", True
        now = system.split("=== RIGHT NOW ===")[-1]
        from .personas import TALK_TYPE_TEXT
        tt = next((k for k, v in TALK_TYPE_TEXT.items() if v in now and k in self.LINES), "neutral")
        used = {h["text"] for h in history if h["role"] == "caller"}
        fresh = [x for x in self.LINES[tt] if x not in used] or self.LINES[tt]
        txt = self.rng.choice(fresh)
        if "ALSO THIS TURN" in now:
            txt += ". also my work email never stops, even at night"
        end = "reached your planned length" in now and self.rng.random() < 0.5  # ignored unless end_policy=persona
        return txt, end
