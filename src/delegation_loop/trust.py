"""How much autonomy a job has earned.

Uses a sliding window scoped to (playbook_version, model_id) so old passes cannot mask
recent regressions, and swapping a model or playbook version resets earned autonomy.
Illustrative thresholds: set them from the cost of a bad accept.
"""
from __future__ import annotations

from collections import deque


class Trust:
    def __init__(
        self,
        passes: int = 0,
        runs: int = 0,
        window: int = 20,
        scope: tuple[int, str] | None = None,
    ) -> None:
        if passes < 0 or runs < 0 or passes > runs:
            raise ValueError("invalid trust counts: require 0 <= passes <= runs")
        self.window = window
        self.scope = scope
        self._history: deque[bool] = deque(maxlen=window)
        # Seed initial history if constructed with counts (e.g., Trust(passes=5, runs=5)).
        failures = runs - passes
        seed = ([False] * failures + [True] * passes)[-window:]
        self._history.extend(seed)

    @property
    def runs(self) -> int:
        return len(self._history)

    @property
    def passes(self) -> int:
        return sum(self._history)

    def bind(self, playbook_version: int, model_id: str) -> None:
        """Bind trust to (playbook_version, model_id); changing either resets autonomy."""
        new_scope = (playbook_version, model_id)
        if self.scope is not None and self.scope != new_scope:
            self.reset()
        self.scope = new_scope

    def record(self, passed: bool) -> None:
        self._history.append(bool(passed))

    def reset(self) -> None:
        """An escaped failure or model/version swap takes autonomy back until re-earned."""
        self._history.clear()


def needs_approval(reversible: bool, trust: Trust, min_runs: int = 5, min_rate: float = 0.9) -> bool:
    if not reversible or trust.runs < min_runs:
        return True
    return trust.passes / trust.runs < min_rate
