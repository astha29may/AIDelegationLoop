"""Proof: checks the HARNESS runs. The agent can read this file but must not change it.

Each check takes (before, after, old, new, playbook) and returns (passed, evidence).
`before` and `after` are dicts of {path: file text}.
"""
import re
from fnmatch import fnmatch


def _word_pattern(term: str) -> re.Pattern[str]:
    return re.compile(rf"\b{re.escape(term)}\b")


def old_name_in_locations(before, after, old, new, pb):
    """Weak by design in v1: it only looks where the playbook already says to look."""
    pat = _word_pattern(old)
    hits = [p for p, text in after.items()
            if any(fnmatch(p, g) for g in pb.locations) and pat.search(text) and p not in pb.allowed]
    return not hits, f"{len(hits)} hit(s) in playbook locations: {hits}"


def old_name_anywhere(before, after, old, new, pb):
    """No blind spot: scans the whole repository using word boundaries."""
    pat = _word_pattern(old)
    hits = [p for p, text in after.items() if pat.search(text) and p not in pb.allowed]
    return not hits, f"{len(hits)} hit(s) anywhere: {hits}"


def history_untouched(before, after, old, new, pb):
    """Historical files must be byte-for-byte identical to before the run."""
    present = [p for p in pb.allowed if p in before]
    changed = [p for p in present if after.get(p) != before[p]]
    return not changed, f"history modified in {changed}" if changed else f"history intact in {present}"


def new_name_applied(before, after, old, new, pb):
    """Every non-historical file that had the old name must now contain the new name."""
    old_pat, new_pat = _word_pattern(old), _word_pattern(new)
    missing = [p for p, text in before.items()
               if p not in pb.allowed and old_pat.search(text) and not new_pat.search(after.get(p, ""))]
    return not missing, f"new name missing in {missing}"


CHECKS = {
    "old_name_in_locations": old_name_in_locations,
    "old_name_anywhere": old_name_anywhere,
    "history_untouched": history_untouched,
    "new_name_applied": new_name_applied,
}
