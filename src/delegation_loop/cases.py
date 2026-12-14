"""Cases are the replay set: every failure that escaped becomes a permanent regression test."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Case:
    name: str
    old: str
    new: str
    repo: dict[str, str]
    history: tuple[str, ...] = ("CHANGELOG.md",)


def load_cases(directory: str | Path) -> list[Case]:
    cases = []
    for path in sorted(Path(directory).glob("*.json")):
        d = json.loads(path.read_text(encoding="utf-8"))
        cases.append(Case(d["name"], d["old"], d["new"], d["repo"], tuple(d.get("history", ()))))
    return cases


def good_outcome(case: Case, after: dict[str, str]) -> bool:
    """Independent ground truth, separate from the playbook's checks, so a lenient check
    cannot approve its own fix:
    1. Same file set (no unexpected deletions or stray files).
    2. No whole-word mentions of `old` outside historical files.
    3. Every non-historical file that had `old` now contains `new` (prevents blanking files).
    4. Historical files are byte-for-byte identical to the original repo.
    """
    if set(after) != set(case.repo):
        return False
    old_pat = re.compile(rf"\b{re.escape(case.old)}\b")
    new_pat = re.compile(rf"\b{re.escape(case.new)}\b")
    no_old_outside = all(not old_pat.search(text) for p, text in after.items() if p not in case.history)
    applied_new = all(
        new_pat.search(after[p])
        for p, text in case.repo.items()
        if p not in case.history and old_pat.search(text)
    )
    history_intact = all(after.get(p) == case.repo[p] for p in case.history if p in case.repo)
    return no_old_outside and applied_new and history_intact
