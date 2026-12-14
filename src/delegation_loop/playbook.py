"""The playbook as a value: loaded from a folder, evolved by proposals, saved with a reason."""
from __future__ import annotations

import importlib.util
import json
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable


@dataclass(frozen=True)
class Playbook:
    name: str
    version: int
    locations: tuple[str, ...]          # process: where the old name can live (fnmatch globs)
    checks: tuple[str, ...]             # proof: names of checks to run
    allowed: tuple[str, ...] = ("CHANGELOG.md",)   # historical files that may keep the old name
    root: Path | None = None            # the folder it was loaded from

    # ---- load / save ----
    @classmethod
    def from_dir(cls, path: str | Path) -> "Playbook":
        root = Path(path)
        data = json.loads((root / "playbook.json").read_text(encoding="utf-8"))
        return cls(
            name=data["name"],
            version=data["version"],
            locations=tuple(data["locations"]),
            checks=tuple(data["checks"]),
            allowed=tuple(data.get("allowed", ())),
            root=root,
        )

    def load_checks(self) -> dict[str, Callable[..., tuple[bool, str]]]:
        """Import checks.py from the playbook folder. The harness owns this code."""
        if self.root is None:
            raise ValueError("Playbook has no root directory; pass checks explicitly.")
        checks_path = self.root / "checks.py"
        spec = importlib.util.spec_from_file_location(f"{self.name}_checks", checks_path)
        if spec is None or spec.loader is None:
            raise ImportError(f"Could not load checks module from {checks_path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.CHECKS

    def save(self, reason: str) -> None:
        """Write playbook.json and append the reason to CHANGELOG.md."""
        if self.root is None:
            raise ValueError("Playbook has no root directory to save to.")
        data = {
            "name": self.name,
            "version": self.version,
            "locations": list(self.locations),
            "checks": list(self.checks),
            "allowed": list(self.allowed),
        }
        (self.root / "playbook.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        with open(self.root / "CHANGELOG.md", "a", encoding="utf-8") as f:
            f.write(f"\n## v{self.version}\n{reason}\n")

    # ---- change ----
    ALLOWED_PROPOSAL_KEYS = {"add_locations", "add_checks", "reason"}

    def evolve(
        self,
        proposal: dict[str, Any],
        available_checks: Iterable[str] | None = None,
    ) -> "Playbook":
        """Apply a proposal. Proposals can only ADD valid locations and checks, never remove or weaken."""
        unknown = set(proposal) - self.ALLOWED_PROPOSAL_KEYS
        if unknown:
            raise ValueError(f"proposal may only add locations and checks; got {sorted(unknown)}")
        new_locations = tuple(g for g in proposal.get("add_locations", ()) if g not in self.locations)
        new_checks = tuple(c for c in proposal.get("add_checks", ()) if c not in self.checks)
        if not new_locations and not new_checks:
            raise ValueError("proposal is a no-op; must add at least one new location or check")
        if available_checks is not None:
            known = set(available_checks)
            bad = [c for c in new_checks if c not in known]
            if bad:
                raise ValueError(f"unknown check(s) in proposal: {bad}")
        return replace(
            self,
            version=self.version + 1,
            locations=self.locations + new_locations,
            checks=self.checks + new_checks,
        )
