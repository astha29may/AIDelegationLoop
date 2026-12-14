"""AI Delegation Loop demo: playbook, proof checks, six-stage run, review gate, autonomy, telemetry."""
from .playbook import Playbook
from .agent import Agent, StandInAgent, LLMAgent, Usage
from .runner import run, in_scope, RunResult
from .gate import review_gate, GateResult
from .cases import Case, load_cases, good_outcome
from .trust import Trust, needs_approval
from .metrics import RunLedger, RunRecord

__all__ = [
    "Playbook", "Agent", "StandInAgent", "LLMAgent", "Usage",
    "run", "in_scope", "RunResult", "review_gate", "GateResult",
    "Case", "load_cases", "good_outcome", "Trust", "needs_approval",
    "RunLedger", "RunRecord",
]
