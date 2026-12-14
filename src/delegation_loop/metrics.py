"""Append-only JSONL run ledger and the six delegation metrics from Part 2."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass
class RunRecord:
    playbook_version: int
    model_id: str
    decision: str          # accept | escalate | stop
    escaped: bool = False
    tokens: int = 0
    latency_ms: float = 0.0


class RunLedger:
    """Stores run and gate events in JSONL (or in memory when path is None)."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self.runs: list[RunRecord] = []
        self.gate_events: list[bool] = []  # True = approved, False = rejected

    def record_run(self, rec: RunRecord) -> None:
        self.runs.append(rec)
        if self.path is not None:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"kind": "run", **asdict(rec)}) + "\n")

    def record_gate(self, approved: bool) -> None:
        self.gate_events.append(bool(approved))
        if self.path is not None:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"kind": "gate", "approved": bool(approved)}) + "\n")

    def summary(self, replay_set_size: int) -> dict[str, Any]:
        """Compute the six headline delegation metrics."""
        total = len(self.runs)
        accepted = [r for r in self.runs if r.decision == "accept"]
        escalated = [r for r in self.runs if r.decision == "escalate"]
        escaped = [r for r in accepted if r.escaped]
        gate_total = len(self.gate_events)
        gate_rejected = sum(1 for ok in self.gate_events if not ok)

        by_model: dict[str, list[RunRecord]] = {}
        for r in self.runs:
            by_model.setdefault(r.model_id, []).append(r)

        return {
            "escape_rate": round(len(escaped) / len(accepted), 4) if accepted else 0.0,
            "escalation_rate": round(len(escalated) / total, 4) if total else 0.0,
            "gate_rejection_rate": round(gate_rejected / gate_total, 4) if gate_total else 0.0,
            "replay_set_size": replay_set_size,
            "tokens_per_accepted_run": round(sum(r.tokens for r in self.runs) / len(accepted), 1) if accepted else 0.0,
            "pass_rate_by_model": {
                m: round(sum(1 for r in rs if r.decision == "accept" and not r.escaped) / len(rs), 4)
                for m, rs in by_model.items()
            },
        }
