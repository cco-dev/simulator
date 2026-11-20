# Aven Conversation Simulator — demo harness v0.1

This harness plays a persona against Aven in the Retell sandbox, using a caller model from a different model family. It records each conversation as a trace and runs the rule-based caller-validity checks. Then it writes a batch report. Everything starts from one command.

```
persona YAML ─► prompt builder ─► caller model (OpenAI / Anthropic / Gemini)
                                      ▲            │ message
                                      │ Aven turn  ▼
                                   Retell chat API (sandbox Aven)
                                      │
             trace (D4 JSONL) ◄───────┘ ─► checks (Layers 1–2) ─► report.md + transcripts
```

## Setup (Windows, once)

```
cd %USERPROFILE%\Downloads\aven_sim
python -m pip install -r requirements.txt
```

## 1. Rehearse offline (no keys, no cost)

```
python -m aven_sim run suites\mock.yaml
```

This uses a scripted copy of Aven's flow and a canned caller. It shows the whole pipeline working, including the trace, transcripts, checks and report. The mock caller doesn't follow its persona, so most of its conversations are rejected. That's expected, and it shows the checker working.

## 2. Run against the real sandbox Aven

1. Edit `suites\demo.yaml`. Set:
   - `aven.agent_id` to the NJIT Simulator agent ID
   - `aven.model_family` to Aven's model family (ask CCO)
   - `caller.provider` and `caller.model` to a different model family from Aven's, using a current model name
   - `caller.price_per_mtok` to your provider's current prices
2. Set the keys in the same window.

   In Command Prompt:
   ```
   set RETELL_API_KEY=key_...
   set OPENAI_API_KEY=sk-...
   ```
   Use `ANTHROPIC_API_KEY` or `GEMINI_API_KEY` instead if you picked that provider. In PowerShell, use `$env:RETELL_API_KEY="key_..."`.
3. Run it:
   ```
   python -m aven_sim run suites\demo.yaml
   ```

Start with `personas: [P04]` and `repeats: 1` to check that everything is connected, then run all four.

## Output: `runs\<run_id>\`

| File | What it is |
|---|---|
| `conversations.jsonl` | One D4 record per conversation. It holds every version, the seed, model, tags and declared turn intent; the turns with active node, timestamp and latency; node and tool events; the termination reason; cost; and the acceptance result. |
| `transcripts\*.txt` | STC-style readable transcripts. Each caller turn is labelled with its persona turn number and declared talk type, and the check results are at the top. |
| `raw\*.json` | Everything Retell returned (`get-chat`), including Retell's post-chat analysis. |
| `report.md` | Pass rate by persona and by reason code, check failures with an example of each, terminations, last Aven node, tool errors and cost. |
| `run.json` | The suite definition, totals, wall-clock time, and whether the run was halted and why. |

## Safety controls (the brief requires these before any batch over 10 conversations)

- **Budget cap.** `budget.max_usd` and `max_conversations` in the suite file. No new conversation starts unless its estimated cost fits under the cap, and a conversation stops partway if the cap is hit.
- **Kill switch.** Create an empty file named `STOP` in the `aven_sim` folder, for example with `type nul > STOP`. Conversations in progress stop at their next turn and no new ones start. Delete the file to run again.
- **Large-batch guard.** Runs of more than 10 real conversations are refused until you set `confirm_large_batch: true`.

## How a conversation runs

- If Aven doesn't speak first, the harness sends `opener` ("hi") as turn 0. It is marked `harness_generated` and isn't counted as a persona turn.
- Answering the name question is marked `phase: intake`. Persona turn 1 is the first answer to a real coaching question, so the persona's turn plan lines up with the coaching part of Aven's flow.
- Every turn, the caller model gets the global standard (`caller_standard.md`), the persona spec, the full turn plan, and a "RIGHT NOW" block with that turn's required talk type and any disruptor due. It replies with JSON: `{"message": ..., "end": ...}`.
- A conversation ends for one of these reasons:
  - `persona_end_state`: the caller set `end`
  - `aven_closed`: Aven reached an End Call node or called the end tool
  - `loop_guard`: Aven's loop guard ended the chat
  - `turn_cap`
  - `error`: logged with detail. The rest of the batch keeps going.

## What the checker does in this version

These checks run on rules:

- Record integrity (L1)
- Caller repetition (C-13)
- Meta-leak (R02)
- Coach bleed, by pattern only (R01)
- Style convergence (R03)
- Banned vocabulary and self-summary (I02)
- Verbosity (I06)
- Compliance creep and uniform turns (L01 and L02), which flag rather than reject

These show as `not_run`, because they need the judge model from D5:

- Talk-type drift (I01)
- Premature yield (I03)
- Disruptor no-show (I04)
- Resolution rush (I05)

The thresholds are first guesses. Calibrate them on P01–P04 before trusting them.

## Personas

`personas\*.json` holds your team's 20 persona files (schema draft-0.2), used as supplied. `personas.py` reads that format directly, and the older flat YAML format still works.

- **Word ranges.** These are parsed from the verbosity text, for example "Moderate, 15-40 words". When the spec says length moves ("lengthens when engaged", "variable"), the range is soft and the checker allows 50% either way. A limit like "never more than 25 words" in a prohibition becomes a hard maximum.
- **Overlapping turn rows.** When two rows cover the same turn (P02 has 1-5 and 3), the narrower row wins.
- **Disruptors.** Disruptor turns come from `ground_truth.expected_disruptor_turns`.
- **First names.** These are placeholders chosen from the persona's gender. Set a real one in `check_overrides.yaml`.
- **`personas\check_overrides.yaml`.** This holds checker settings that aren't part of the clinical spec: banned words taken from each "no clinical vocabulary" rule, words allowed only after Aven uses them first (P02's "stress"), and the turn range the word count applies to (P19, before the pivot).
- **Safety guard.** A persona whose `safety_content` isn't "None" is refused. Harm-disclosure personas are CCO's and run separately (D8).
- **Validation.** Every turn from 1 to the target length must have a declared intent, or the file is rejected with the turns that are missing.
- **Clinical status.** All 20 files are marked `draft_not_clinically_approved`, and the report says so.

To see what the caller model receives at a given turn:

```
python -m aven_sim prompt P05 2
```

## Limits of this demo, stated plainly

- Depth 0 only: no demographic attributes, no registry database, no Streamlit page.
- No judge model, no batch realism measures, no same-seed confirmation re-runs.
- Retell's `combined_cost` is assumed to be in cents. Check one run against the Retell dashboard.
- The harness reads node and tool events the same way `aven_text_chat.py` does, by checking which fields each message has. If Retell's message format differs for this agent, adjust `classify()` in `aven_sim/aven.py`.
- Never put API keys in suite files, docs or the repo.

## Tests

```
python -m pytest -q
```

These check the request formats for all three caller providers, the Retell client against a simulated API, the budget cap, the kill switch and the large-batch guard.
