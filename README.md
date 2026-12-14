# AI Delegation Loop demo

A runnable, zero-dependency companion to the article series **The AI Delegation Loop**
([Part 1: the concept](https://medium.com/towards-artificial-intelligence/the-ai-delegation-loop-stop-building-an-agent-for-every-job-6d16c09f41f0). Part 2: building the playbook and the review gate).

The idea in one line: keep one general agent, write a **playbook** per job, and when a run goes wrong,
fix the playbook, not the chat. The agent may *propose* a playbook change, but a **review gate** decides,
by replaying the failed case and every earlier case (`pass^k` for stochastic models) against independent ground truth.

No external dependencies. Python 3.10 or newer.

## Run it

```bash
python3 run_demo.py                      # deterministic StandInAgent on a temporary copy
python3 run_demo.py --apply              # writes the approved v2 into playbooks/ and its CHANGELOG
python3 run_demo.py --llm --trials 3     # runs with LLMAgent (OPENAI_API_KEY) + pass^3 gating
python3 -m unittest discover -s tests -v # runs all 26 unit tests
```

## Architecture

```mermaid
flowchart TB
    subgraph GOV["Playbook & Regression Registry (Read-Only to Agent)"]
        PB["Playbook vN<br/>SKILL.md + playbook.json<br/>scripts/ + references/"]
        CHK["checks.py<br/>(Harness-Owned Proof)"]
        CASES["cases/<br/>(Replay Regression Set)"]
        CL["CHANGELOG.md<br/>(Version & Escape Audit Trail)"]
    end

    subgraph CP["Control Plane — Delegation Harness (Trusted)"]
        S1["1. SPECIFY<br/>Task inputs + Playbook vN"]
        S3["3. MONITOR<br/>in_scope (create / edit / delete)"]
        S4["4. VERIFY<br/>Execute checks.py in harness"]
        S5{"5. DECIDE<br/>Checks × Reversibility × Trust"}
        TRUST[("Trust Ledger<br/>(playbook_ver, model_id)<br/>Sliding window + escape reset")]
        LEDGER[("RunLedger (JSONL)<br/>6 delegation metrics")]

        subgraph S6["6. CALIBRATE — Review Gate"]
            PROP["Proposal Validation<br/>(add-only + known checks)"]
            REPLAY["Replay Engine<br/>Failed case + cases/ (pass^k)"]
            ORACLE{"Independent Ground Truth<br/>(good_outcome)"}
            HUMAN["Human Approval & Merge"]
        end
    end

    subgraph DP["Data Plane — Isolated Sandbox (Untrusted)"]
        S2["2. DELEGATE<br/>LLMAgent or StandInAgent"]
        WS["Target Repo"]
    end

    OUT_STOP["STOP"]
    OUT_ESC["ESCALATE"]
    OUT_APP["ACCEPT (auto or approval)"]
    ESCAPE["Escape Detected"]

    PB --> S1 --> S2 <--> WS --> S3
    S3 -->|"Out of scope"| OUT_STOP
    S3 -->|"In scope"| S4
    CHK -.->|"Imported by harness"| S4
    S4 --> S5
    TRUST --> S5
    S5 -->|"Check failed"| OUT_ESC
    S5 -->|"Passed"| OUT_APP
    S5 --> LEDGER
    OUT_APP -.->|"Wrong in prod"| ESCAPE
    ESCAPE --> TRUST
    ESCAPE --> CASES
    ESCAPE --> PROP
    PB --> PROP -->|"Invalid"| OUT_ESC
    PROP -->|"Candidate vN+1"| REPLAY
    CASES --> REPLAY --> ORACLE
    ORACLE -->|"Regression / escape"| OUT_ESC
    ORACLE -->|"All pass"| HUMAN --> PB
    HUMAN --> CL
```

## The sample use case

Rename a plan tier across a repository (`src/`, `docs/`, `templates/`), preserving non-tier words (`Product`, `Proportional Billing`) and keeping historical release notes (`CHANGELOG.md`) byte-for-byte unchanged.

1. **Run 1, playbook v1.** The playbook only looks in `src/*` and `docs/*`, and its only code check shares that blind spot.
   Every check passes and `Trust` auto-accepts, but `templates/invoice.html` still has `Pro`. This is an *escape*.
2. **The agent proposes fixes.** Three proposals, three outcomes:
   - edit every file (`*`): **rejected**, replay shows it modifies `CHANGELOG.md`
   - remove a check: **refused**, proposals can only add known locations and checks
   - add `templates/*` plus `old_name_anywhere` and `new_name_applied`: **approved**
3. **Run 2, playbook v2.** Same job, now correct (`requires_approval: True` until v2 earns trust). The change and its cause are written to `CHANGELOG.md`.
4. **Autonomy & metrics.** The escape resets the sliding-window `Trust` ledger. Five clean runs earn auto-accept back; an irreversible job or a model swap (`trust.bind(v2, "new-model-v2")`) requires approval again. `RunLedger` prints the 6 headline metrics.

## Layout

```text
playbooks/rename-plan-tier/     the playbook, packaged as an Agent Skill
  SKILL.md                      process: steps, done criteria, edge cases
  playbook.json                 machine-readable process and proof settings (the versioned part)
  checks.py                     proof: checks the HARNESS runs; the agent must not edit it
  scripts/                      toolbox: find_name.py, snapshot_test.sh
  references/                   toolbox: PR template, one good example
  CHANGELOG.md                  why each version changed, and which run caused it
cases/                          the replay set: every escaped failure becomes a regression test
src/delegation_loop/
  playbook.py                   load, evolve (add-only + check validation), save with a reason
  agent.py                      Agent protocol, StandInAgent (deterministic), LLMAgent (OpenAI-compatible HTTP)
  runner.py                     stages 1 to 5: specify, delegate, monitor (incl. deletions), verify, decide
  gate.py                       stage 6: review gate with pass^k replay and explicit escape reporting
  cases.py                      case loading and independent ground-truth oracle
  trust.py                      sliding-window autonomy scoped to (playbook_version, model_id)
  metrics.py                    append-only JSONL RunLedger and 6 delegation metrics
tests/test_loop.py              26 unit tests
run_demo.py                     end-to-end walkthrough (--apply, --llm, --trials)
```

## The six stages, in code

| Stage | Where |
| --- | --- |
| 1. Specify | `run()` inputs plus `SKILL.md` and `playbook.json` |
| 2. Delegate | `StandInAgent` or `LLMAgent` in `agent.py` |
| 3. Monitor | `in_scope()` in `runner.py`: creations, edits, or deletions outside `locations` stop the run |
| 4. Verify | `checks.py` checks `(before, after, old, new, pb)` run by the harness |
| 5. Decide | `run()` returns `accept`/`escalate`/`stop` + `requires_approval` from `Trust` |
| 6. Calibrate | `review_gate(..., trials=k)` in `gate.py`, then `Playbook.save()` |

## Plug in a real model (`LLMAgent`)

`LLMAgent` uses only Python's standard library (`urllib.request`) and works with OpenAI, Azure OpenAI (v1), GitHub Models, Ollama, or vLLM:

```bash
export OPENAI_API_KEY="sk-..."
export OPENAI_MODEL="gpt-4o-mini"          # optional
export OPENAI_BASE_URL="https://api.openai.com/v1"  # optional
python3 run_demo.py --llm --trials 3
```

Or implement the `Agent` protocol directly:

```python
def my_agent(repo: dict[str, str], old: str, new: str, playbook: Playbook) -> dict[str, str]:
    """Return the repository after the run: {path: file text}."""
```

When you move to a new model, `Trust.bind(playbook.version, model_id)` automatically resets autonomy until the new model proves itself through `cases/` and clean runs.

## Add your own job

1. Copy `playbooks/rename-plan-tier/` and edit `SKILL.md`, `playbook.json`, and `checks.py`.
2. Add fixtures to `cases/` (start with your worst past failure).
3. Keep at least one check that does not share the process's blind spot.
