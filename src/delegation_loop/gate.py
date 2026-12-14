"""Stage 6, calibrate, through a review gate: the agent proposes, the gate decides."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from .agent import Agent
from .cases import Case, good_outcome
from .playbook import Playbook
from .runner import run


@dataclass
class GateResult:
    approved: bool
    candidate: Playbook
    problems: list[str] = field(default_factory=list)


def review_gate(
    proposal: dict[str, Any],
    pb: Playbook,
    failed_case: Case,
    replay_cases: list[Case],
    agent: Agent,
    checks: dict[str, Callable[..., tuple[bool, str]]] | None = None,
    *,
    trials: int = 1,
) -> GateResult:
    """Replay the failed case and every earlier case against the candidate playbook.

    Approve only if every replay across `trials` (pass^k for stochastic LLMs) is
    accepted AND correct by independent ground truth.
    """
    if trials < 1:
        raise ValueError("trials must be >= 1")
    checks = checks if checks is not None else pb.load_checks()
    try:
        candidate = pb.evolve(proposal, available_checks=checks.keys())
    except ValueError as e:
        return GateResult(False, pb, [str(e)])

    problems: list[str] = []
    ordered = [failed_case] + [c for c in replay_cases if c.name != failed_case.name]
    for case in ordered:
        for attempt in range(1, trials + 1):
            result = run(case.repo, case.old, case.new, candidate, agent, checks)
            prefix = f"{case.name} (trial {attempt}/{trials})" if trials > 1 else case.name
            if result.decision != "accept":
                problems.append(f"{prefix}: {result.decision} {result.failed}")
                break
            if not good_outcome(case, result.repo):
                problems.append(f"{prefix}: escape (checks passed, ground truth failed)")
                break
    return GateResult(not problems, candidate, problems)
