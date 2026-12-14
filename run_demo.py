#!/usr/bin/env python3
"""Run the AI Delegation Loop demo end to end.

    python3 run_demo.py                      # deterministic StandInAgent on a temporary copy
    python3 run_demo.py --apply              # writes the approved v2 into playbooks/ (and its CHANGELOG)
    python3 run_demo.py --llm --trials 3     # uses LLMAgent (requires OPENAI_API_KEY) with pass^3 gating
"""
import argparse
import json
import os
import shutil
import sys
import tempfile
from contextlib import nullcontext
from pathlib import Path

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT / "src"))

from delegation_loop import (LLMAgent, Playbook, RunLedger, RunRecord, StandInAgent, Trust,  # noqa: E402
                             good_outcome, load_cases, needs_approval, review_gate, run)


def _load_dotenv(path: Path) -> None:
    """Minimal stdlib .env loader (does not overwrite existing environment variables)."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and value and key not in os.environ:
            os.environ[key] = value


def main():
    _load_dotenv(ROOT / ".env")
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="write the approved playbook version into playbooks/")
    ap.add_argument("--llm", action="store_true", help="use LLMAgent (OpenAI-compatible API via OPENAI_API_KEY)")
    ap.add_argument("--trials", type=int, default=1, help="replay trials per case in review_gate (pass^k)")
    args = ap.parse_args()

    src = ROOT / "playbooks" / "rename-plan-tier"
    ctx = nullcontext(src.parent) if args.apply else tempfile.TemporaryDirectory()

    with ctx as tmp:
        work = src if args.apply else Path(tmp) / "rename-plan-tier"
        if not args.apply:
            shutil.copytree(src, work)

        agent = LLMAgent() if args.llm else StandInAgent()
        pb = Playbook.from_dir(work)
        cases = load_cases(ROOT / "cases")
        failed = next(c for c in cases if "invoice" in c.name)
        trust = Trust(passes=5, runs=5, scope=(pb.version, agent.model_id))
        ledger = RunLedger()

        print(f"== Run 1 with playbook v{pb.version} ({failed.name}) | agent={agent.model_id}")
        r = run(failed.repo, failed.old, failed.new, pb, agent, trust=trust, reversible=True)
        ok = good_outcome(failed, r.repo)
        usage = getattr(agent, "last_usage", None)
        ledger.record_run(RunRecord(
            playbook_version=pb.version,
            model_id=agent.model_id,
            decision=r.decision,
            escaped=(r.decision == "accept" and not ok),
            tokens=usage.total_tokens if usage else 0,
            latency_ms=usage.latency_ms if usage else 0.0,
        ))
        print(f"   decision: {r.decision} | requires_approval: {r.requires_approval} | "
              f"checks failed: {r.failed or 'none'} | actually correct: {ok}")
        if r.decision == "accept" and not ok:
            print("   -> an accepted run that is wrong is an ESCAPE")
        elif r.decision == "stop":
            print("   -> Stage 3 halted an out-of-scope edit before it could ship")
        trust.reset()
        print(f"   autonomy after incident: needs approval = {needs_approval(True, trust)}")

        print(f"\n== Stage 6: the agent proposes, the review gate decides (pass^{args.trials})")
        proposals = [
            ("too broad: let the agent edit every file",
             {"add_locations": ["*"], "reason": "Broadened locations to '*'."}),
            ("weakens the proof: remove a check",
             {"remove_checks": ["history_untouched"]}),
            ("scoped fix: add templates and whole-repo + applied checks",
             {"add_locations": ["templates/*"], "add_checks": ["old_name_anywhere", "new_name_applied"],
              "reason": f"Incident in '{failed.name}': invoice template was outside playbook locations."}),
        ]
        approved = None
        for label, proposal in proposals:
            g = review_gate(proposal, pb, failed, cases, agent, trials=args.trials)
            ledger.record_gate(g.approved)
            print(f"   [{label}] -> {'APPROVED' if g.approved else 'REJECTED'}")
            for p in g.problems:
                print(f"       {p}")
            if g.approved:
                approved = (g.candidate, proposal.get("reason", label))

        if approved is None:
            sys.exit("No proposal was approved by the review gate.")

        pb2, reason = approved
        print(f"\n== Run 2 with playbook v{pb2.version}")
        r = run(failed.repo, failed.old, failed.new, pb2, agent, trust=trust, reversible=True)
        ok = good_outcome(failed, r.repo)
        usage = getattr(agent, "last_usage", None)
        ledger.record_run(RunRecord(
            playbook_version=pb2.version,
            model_id=agent.model_id,
            decision=r.decision,
            escaped=(r.decision == "accept" and not ok),
            tokens=usage.total_tokens if usage else 0,
            latency_ms=usage.latency_ms if usage else 0.0,
        ))
        print(f"   decision: {r.decision} | requires_approval: {r.requires_approval} | actually correct: {ok}")

        pb2.save(reason)
        print(f"\nSaved v{pb2.version} to {work}")
        print("CHANGELOG tail:\n" + "".join(
            "   " + l for l in (work / "CHANGELOG.md").read_text(encoding="utf-8").splitlines(True)[-4:]
        ))
        if not args.apply:
            print("(temporary copy; run with --apply to write into playbooks/)")

        print("\n== Autonomy: earned again, one clean run at a time (sliding window)")
        for _ in range(5):
            trust.record(True)
        print(f"   after {trust.runs} clean runs on v{pb2.version}: needs approval = {needs_approval(True, trust)}")
        print(f"   irreversible job, same record: needs approval = {needs_approval(False, trust)}")
        trust.bind(pb2.version, "new-model-v2")
        print(f"   after model swap to new-model-v2: needs approval = {needs_approval(True, trust)}")

        print("\n== Delegation metrics snapshot")
        print("   " + json.dumps(ledger.summary(replay_set_size=len(cases)), indent=2).replace("\n", "\n   "))


if __name__ == "__main__":
    main()
