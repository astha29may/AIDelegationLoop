# The AI Delegation Loop: Building the Playbook and the Review Gate

> Your agent opened a clean PR, every check passed, and it auto-merged. Two days later a customer forwards an invoice still showing the old plan name. That's an **escape** — and fixing it in chat guarantees it happens again next month.

*Part 2 of 2. [Part 1](https://medium.com/towards-artificial-intelligence/the-ai-delegation-loop-stop-building-an-agent-for-every-job-6d16c09f41f0) introduced the AI Delegation Loop. This part builds a runnable, zero-dependency Python implementation: a versioned playbook, harness-owned proof checks, a six-stage control loop, a `pass^k` review gate, model-scoped autonomy, and a run ledger.*

**Companion repository:** [GitHub — AI Delegation Loop Demo](https://github.com/YOUR-USERNAME/ai-delegation-loop) *(replace with your published repo URL)*.

## What we build

We automate the job from Part 1: renaming a plan tier across a repository (`Pro` → `Team`, while preserving non-tier words like `Product` / `Proportional` and keeping historical `CHANGELOG.md` byte-for-byte intact).

> **Why use an agent here instead of `ripgrep`/`sed`?** A literal string rename could be a codemod. We intentionally keep the task minimal so the **harness invariants** — scope guards, blind-spot-free proof, `pass^k` gating, and trust decay — stay front and center. Swap in any semantic job (migration, incident triage, compliance review) and the control plane doesn't change.

The build has five pieces, with zero external dependencies:

1. **A playbook folder** (`SKILL.md` + `playbook.json` + toolbox scripts/references + `CHANGELOG.md`).
2. **Proof checks as code** (`checks.py`) imported and executed by the harness, never by the agent.
3. **A six-stage control loop**: specify, delegate, monitor, verify, decide, and calibrate.
4. **A review gate** that enforces add-only proposals and replays the failed case and regression suite (`pass^k` for stochastic models) against independent ground truth.
5. **Model-scoped sliding-window autonomy & telemetry** (`Trust` + append-only JSONL `RunLedger`).

The repo ships two interchangeable agents behind the same `Agent` protocol: a deterministic `StandInAgent` for zero-cost CI/tests, and a stdlib-only `LLMAgent` for any OpenAI-compatible endpoint (OpenAI, Azure OpenAI, GitHub Models, Ollama, vLLM). Swap them with `--llm` and the entire control plane stays identical.

## Architecture: Control Plane vs. Data Plane

The key production invariant is **strict separation between the trusted Control Plane (harness) and the untrusted Data Plane (agent + workspace)**. Repo files are untrusted input (prompt injection risk); the agent can read the playbook and edit the target workspace, but only the harness enforces scope, executes `checks.py`, evaluates ground truth, updates `Trust`, and promotes playbook versions.

![The AI Delegation Loop — Control Plane vs. Data Plane Architecture](./assets/architecture.png)

## The playbook folder

The playbook is packaged as an Agent Skill: a folder with a `SKILL.md` file, machine-readable `playbook.json`, scripts, and references. It lives in a repository the agent can read but **cannot merge into**.

```text
playbooks/rename-plan-tier/
  SKILL.md              process: steps, done criteria, edge cases
  scripts/
    find_name.py        toolbox: search code, templates, and docs
    snapshot_test.sh    toolbox: run invoice snapshot tests
  references/
    pr_template.md      toolbox: pull request template
    good_example.md     toolbox: one past rename that went well
  playbook.json         machine-readable scope, checks, version
  checks.py             proof: harness-run checks (read-only)
  CHANGELOG.md          why each version changed + escape cause
```

`SKILL.md` delegates location discovery to `playbook.json` so the process and machine-readable scope never drift out of sync:

```markdown
---
name: rename-plan-tier
description: Rename a plan tier across code, templates and docs,
  then open a pull request. Use when a tier name changes.
---

# Rename a plan tier

## Inputs
Old name, new name, and the repository to change.

## Where tier names live
The source of truth is `locations` in `playbook.json`. Start there,
and treat any file outside those locations as a place to check.

## Steps
1. Run `scripts/find_name.py <repo> <old name>` and list every hit.
2. Change each hit except `allowed` files in `playbook.json`.
3. Run `scripts/snapshot_test.sh <repo> <old name>`.
4. Open a pull request using `references/pr_template.md`.

## Done means
The checks in `checks.py` pass. Report their output, not a summary.

## Edge cases
Historical release notes (`CHANGELOG.md`) keep the old name.
```

Two security details matter in production. First, `CHANGELOG.md` inside the playbook records every version and the escape that caused it. Second, `checks.py` is imported dynamically by the harness (`Playbook.load_checks`), which means **if the agent ever gets write access to the playbook directory, it gets arbitrary code execution in the harness**. Keep the playbook store read-only to the agent and run checks inside a separate trust boundary (read-only mount, signed commits, or sandboxed subprocess).

## Proof checks as code

The playbook is a frozen dataclass (`Playbook`), so each version is an immutable value that can be diffed, replayed, and rolled back. Every check receives `(before, after, old, new, pb)` and returns `(passed, evidence)`:

```python
@dataclass(frozen=True)
class Playbook:
    name: str
    version: int
    locations: tuple[str, ...]
    checks: tuple[str, ...]
    allowed: tuple[str, ...] = ("CHANGELOG.md",)
    root: Path | None = None


def _word_pattern(term: str) -> re.Pattern[str]:
    return re.compile(rf"\b{re.escape(term)}\b")


def old_name_in_locations(before, after, old, new, pb):
    pat = _word_pattern(old)
    hits = [
        p for p, text in after.items()
        if any(fnmatch(p, g) for g in pb.locations)
        and pat.search(text)
        and p not in pb.allowed
    ]
    return not hits, f"{len(hits)} hit(s) in locations: {hits}"


def old_name_anywhere(before, after, old, new, pb):
    pat = _word_pattern(old)
    hits = [
        p for p, text in after.items()
        if pat.search(text) and p not in pb.allowed
    ]
    return not hits, f"{len(hits)} hit(s) anywhere: {hits}"


def history_untouched(before, after, old, new, pb):
    present = [p for p in pb.allowed if p in before]
    changed = [p for p in present if after.get(p) != before[p]]
    msg = (
        f"history modified in {changed}"
        if changed
        else f"history intact in {present}"
    )
    return not changed, msg


def new_name_applied(before, after, old, new, pb):
    old_pat, new_pat = _word_pattern(old), _word_pattern(new)
    missing = [
        p for p, text in before.items()
        if p not in pb.allowed
        and old_pat.search(text)
        and not new_pat.search(after.get(p, ""))
    ]
    return not missing, f"new name missing in {missing}"
```

Notice three production details that naive checks miss:
- **No shared blind spot**: `old_name_in_locations` only scans `pb.locations`, which is how `templates/invoice.html` escaped in v1. `old_name_anywhere` scans the entire repo.
- **Word-boundary matching (`\b`)**: Naive substring checks corrupt `"Product"` and `"Proportional Billing"` when renaming `"Pro"` → `"Team"`.
- **Before/after diff invariants**: `history_untouched` checks exact byte equality (`after.get(p) != before[p]`), not just `old in after[p]`. And `new_name_applied` ensures an agent cannot pass `old_name_anywhere` by simply deleting or blanking files.

## The run: six stages, real LLM adapter, and a `pass^k` review gate

Stages 1–5 live in `runner.py`. Stage 3 (`in_scope`) checks the union `set(before) | set(after)` so file **creations, edits, and deletions** outside `pb.locations` all halt the run immediately. Stage 5 fuses check results with `Trust` to decide whether human approval is required:

```python
def in_scope(before, after, pb) -> bool:
    """Stage 3: every created, edited, or deleted file must be in scope."""
    all_paths = set(before) | set(after)
    changed = [p for p in all_paths if after.get(p) != before.get(p)]
    return all(
        any(fnmatch(p, g) for g in pb.locations) for p in changed
    )


def run(
    repo, old, new, pb, agent, checks=None, *, trust=None, reversible=True
) -> RunResult:
    checks = checks if checks is not None else pb.load_checks()
    after = agent(repo, old, new, pb)                      # 2. delegate
    if not in_scope(repo, after, pb):                      # 3. monitor
        return RunResult(
            "stop", after, ["out-of-scope change"], requires_approval=True
        )
    evidence = [                                           # 4. verify
        (name, *checks[name](repo, after, old, new, pb))
        for name in pb.checks
    ]
    failed = [f"{n}: {ev}" for n, ok, ev in evidence if not ok]
    if failed:                                             # 5. decide
        return RunResult(
            "escalate", after, failed, evidence, requires_approval=True
        )
    if trust is not None:
        model_id = getattr(agent, "model_id", type(agent).__name__)
        trust.bind(pb.version, model_id)
        approval = needs_approval(reversible, trust)
    else:
        approval = True
    return RunResult(
        "accept", after, [], evidence, requires_approval=approval
    )
```

Stage 6 (`review_gate`) enforces three invariants:
1. **Add-only, validated proposals**: `Playbook.evolve()` rejects unknown keys (such as `remove_checks`), no-op proposals, and unknown check names before any replay runs.
2. **Independent ground truth (`good_outcome`)**: Checks can be lenient, so the gate verifies every replay against an independent oracle (exact file set, no `\b<old>\b` outside history, `\b<new>\b` applied, history byte-identical). Escapes during replay are surfaced explicitly.
3. **Stochastic gating (`pass^k` via `trials`)**: Real LLMs are non-deterministic. A single passing run (`k=1`) does not prove non-regression; `trials=3` requires every case to pass 3 consecutive times before promotion.

```python
def review_gate(
    proposal, pb, failed_case, replay_cases, agent,
    checks=None, *, trials: int = 1,
) -> GateResult:
    checks = checks if checks is not None else pb.load_checks()
    try:
        candidate = pb.evolve(proposal, available_checks=checks.keys())
    except ValueError as e:
        return GateResult(False, pb, [str(e)])

    problems = []
    ordered = [failed_case] + [
        c for c in replay_cases if c.name != failed_case.name
    ]
    for case in ordered:
        for attempt in range(1, trials + 1):
            res = run(case.repo, case.old, case.new, candidate, agent, checks)
            tag = (
                f"{case.name} (trial {attempt}/{trials})"
                if trials > 1
                else case.name
            )
            if res.decision != "accept":
                problems.append(f"{tag}: {res.decision} {res.failed}")
                break
            if not good_outcome(case, res.repo):
                problems.append(
                    f"{tag}: escape (checks passed, ground truth failed)"
                )
                break
    return GateResult(not problems, candidate, problems)
```

### Running the deterministic demo vs. a real model (`LLMAgent`)

Running the default deterministic demo (`python3 run_demo.py`) gives:

```text
== Run 1 with playbook v1 (2026-11 invoice template missed) | agent=stand-in
   decision: accept | requires_approval: False | checks failed: none | actually correct: False
   -> an accepted run that is wrong is an ESCAPE
   autonomy after escape: needs approval = True

== Stage 6: the agent proposes, the review gate decides (pass^1)
   [too broad: let the agent edit every file] -> REJECTED
       2026-11 invoice template missed: escalate ["history_untouched: history modified in ['CHANGELOG.md']"]
       2026-09 rename Starter to Basic: escalate ["history_untouched: history modified in ['CHANGELOG.md']"]
   [weakens the proof: remove a check] -> REJECTED
       proposal may only add locations and checks; got ['remove_checks']
   [scoped fix: add templates and whole-repo + applied checks] -> APPROVED

== Run 2 with playbook v2
   decision: accept | requires_approval: True | actually correct: True
```

Read it line by line:
- **Run 1 is accepted and wrong (an escape).** Every check in v1 passed, `Trust` allowed auto-accept (`requires_approval: False`), yet `templates/invoice.html` still had `Pro`. The escape resets autonomy immediately.
- **The broad edit (`*`) is rejected.** Replay catches that an agent permitted to edit `*` modifies `CHANGELOG.md` across both the failed case and the earlier regression case.
- **Weakening the proof (`remove_checks`) is refused** before replay even runs.
- **The scoped fix is approved**, adding `templates/*`, `old_name_anywhere`, and `new_name_applied`.
- **Run 2 is accepted and correct**, and still requires human approval (`requires_approval: True`) until v2 earns its own track record.

To run the exact same loop with a real LLM and `pass^3` stochastic gating, `src/delegation_loop/agent.py` ships a stdlib-only `LLMAgent` that loads `SKILL.md` as its system prompt, calls any OpenAI-compatible `/v1/chat/completions` endpoint, and records token/latency telemetry:

```bash
export OPENAI_API_KEY="sk-..."
python3 run_demo.py --llm --trials 3
```

```text
== Run 1 with playbook v1 (2026-11 invoice template missed) | agent=gpt-5.6-sol
   decision: stop | requires_approval: True | checks failed: ['out-of-scope change'] | actually correct: True
   -> Stage 3 halted an out-of-scope edit before it could ship
   autonomy after incident: needs approval = True

== Stage 6: the agent proposes, the review gate decides (pass^3)
   [too broad: let the agent edit every file] -> REJECTED
       2026-11 invoice template missed (trial 1/3): escalate ["old_name_in_locations: 1 hit(s) in playbook locations: ['templates/invoice.html']"]
   [weakens the proof: remove a check] -> REJECTED
       proposal may only add locations and checks; got ['remove_checks']
   [scoped fix: add templates and whole-repo + applied checks] -> APPROVED

== Run 2 with playbook v2
   decision: accept | requires_approval: True | actually correct: True

== Delegation metrics snapshot
   {
     "escape_rate": 0.0,
     "escalation_rate": 0.0,
     "gate_rejection_rate": 0.6667,
     "replay_set_size": 2,
     "tokens_per_accepted_run": 1186.0,
     "pass_rate_by_model": { "gpt-5.6-sol": 0.5 }
   }
```

Notice how a real stochastic model behaves differently from the deterministic stand-in — and why the harness exists: on Run 1, the model tried to edit `templates/invoice.html` anyway and **Stage 3 (`in_scope`) stopped it**; under the vague `*` proposal, the model missed the template on trial 1/3 and **Stage 6 rejected it**; only the explicitly scoped `templates/*` + whole-repo proof proposal passed all `pass^3` replays.

## How much autonomy a job earns

Stage 5 sets autonomy from two facts — **reversibility** and **track record** — never from how confident the model sounds:

![Earned Autonomy: Reversibility × Sliding-Window Track Record](./assets/autonomy-matrix.png)

A naive `passes / runs` counter has two production failure modes:
1. **Stale history masks regressions**: after 95 clean runs, 10 consecutive failures still leave `95/105 = 90.5%`.
2. **Model swaps inherit unearned trust**: moving from Model A to Model B can silently break a playbook.

`Trust` in `src/delegation_loop/trust.py` solves both with a **sliding window** (`deque(maxlen=20)`) bound to `(playbook_version, model_id)`. One escaped failure calls `trust.reset()`, and calling `trust.bind(pb.version, model_id)` with a new playbook version or model automatically drops autonomy back to human approval until the new pair earns it.

```python
def needs_approval(
    reversible: bool, trust: Trust,
    min_runs: int = 5, min_rate: float = 0.9,
) -> bool:
    if not reversible or trust.runs < min_runs:
        return True
    return trust.passes / trust.runs < min_rate
```

## Measuring whether delegation works

Track six measures per job using an append-only JSONL run ledger (`RunLedger` in `src/delegation_loop/metrics.py`). The headline metric is **escape rate**, because it measures the exact gap between your proof and reality.

![Six Metrics to Measure Whether Delegation Actually Works](./assets/delegation-metrics.png)

Every escape appends a fixture to `cases/`, turning each production miss into a permanent regression test.

## Takeaways

1. Package each job as a versioned playbook folder (`SKILL.md` for process, `playbook.json` for scope/checks, `checks.py` for harness-owned proof).
2. Enforce scope and proof strictly in the **Control Plane** — check creations, edits, *and* deletions, and never let the agent edit `checks.py`.
3. Gate every playbook change through an add-only **review gate** with independent ground truth and `pass^k` replay for stochastic models.
4. Scope autonomy to `(playbook_version, model_id)` over a **sliding window**, and let a single escape reset it to human approval.
5. Log every run and gate decision to a ledger and track **escape rate** first.

Clone the [companion repository](https://github.com/YOUR-USERNAME/ai-delegation-loop), run `python3 run_demo.py --llm --trials 3` against your own model, and adapt `playbooks/rename-plan-tier/` to a job your team runs every week.

## Sources

- [Don't Build Agents, Build Skills Instead](https://ai.engineer/talks/agent-skills), Barry Zhang and Mahesh Murag, AI Engineer Code 2025
- [Agent Skills join the Agentic AI Foundation](https://claude.com/changelog/agent-skills-agentic-ai-foundation), Anthropic changelog, October 22, 2026
- [Large Language Models Cannot Self-Correct Reasoning Yet](https://arxiv.org/abs/2310.01798), Huang et al., ICLR 2024
- [The AI Delegation Loop: Stop Building an Agent for Every Job (Part 1)](https://medium.com/towards-artificial-intelligence/the-ai-delegation-loop-stop-building-an-agent-for-every-job-6d16c09f41f0), Astha Agarwal, Medium
