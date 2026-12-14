"""Stages 1 to 5 of one delegated run: specify, delegate, monitor, verify, decide."""
from __future__ import annotations

from dataclasses import dataclass, field
from fnmatch import fnmatch
from typing import Callable

from .agent import Agent
from .playbook import Playbook
from .trust import Trust, needs_approval


@dataclass
class RunResult:
    decision: str                      # accept | escalate | stop
    repo: dict[str, str]               # the repository after the run
    failed: list[str] = field(default_factory=list)
    evidence: list[tuple[str, bool, str]] = field(default_factory=list)   # (check, passed, evidence)
    requires_approval: bool = True     # Stage 5 autonomy gate (False only when Trust allows auto-accept)


def in_scope(before: dict[str, str], after: dict[str, str], pb: Playbook) -> bool:
    """Stage 3, monitor: every created, modified, or deleted file must be inside pb.locations."""
    all_paths = set(before) | set(after)
    changed = [p for p in all_paths if after.get(p) != before.get(p)]
    return all(any(fnmatch(p, g) for g in pb.locations) for p in changed)


def run(
    repo: dict[str, str],
    old: str,
    new: str,
    pb: Playbook,
    agent: Agent,
    checks: dict[str, Callable[..., tuple[bool, str]]] | None = None,
    *,
    trust: Trust | None = None,
    reversible: bool = True,
) -> RunResult:
    """Stage 1 is the inputs (repo, old, new) plus the playbook's process and done criteria."""
    checks = checks if checks is not None else pb.load_checks()
    after = agent(repo, old, new, pb)                                           # stage 2, delegate
    if not in_scope(repo, after, pb):                                           # stage 3, monitor
        return RunResult("stop", after, ["out-of-scope change"], requires_approval=True)
    evidence = [(name, *checks[name](repo, after, old, new, pb)) for name in pb.checks]  # stage 4, verify
    failed = [f"{name}: {ev}" for name, ok, ev in evidence if not ok]
    if failed:
        return RunResult("escalate", after, failed, evidence, requires_approval=True)    # stage 5, decide
    if trust is not None:
        model_id = getattr(agent, "model_id", type(agent).__name__)
        trust.bind(pb.version, model_id)
        approval = needs_approval(reversible, trust)
    else:
        approval = True
    return RunResult("accept", after, [], evidence, requires_approval=approval)          # stage 5, decide
