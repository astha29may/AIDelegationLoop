import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "src"))

from delegation_loop import (LLMAgent, Playbook, RunLedger, RunRecord, StandInAgent, Trust,  # noqa: E402
                             good_outcome, load_cases, needs_approval, review_gate, run)

AGENT = StandInAgent()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.dir = self.tmp / "rename-plan-tier"
        shutil.copytree(ROOT / "playbooks" / "rename-plan-tier", self.dir)
        self.pb = Playbook.from_dir(self.dir)
        self.cases = load_cases(ROOT / "cases")
        self.failed = next(c for c in self.cases if "invoice" in c.name)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestRun(Base):
    def test_v1_accepts_a_wrong_result(self):
        r = run(self.failed.repo, self.failed.old, self.failed.new, self.pb, AGENT)
        self.assertEqual(r.decision, "accept")
        self.assertFalse(good_outcome(self.failed, r.repo))   # the escape

    def test_word_boundary_preserves_product_and_proportional(self):
        r = run(self.failed.repo, self.failed.old, self.failed.new, self.pb, AGENT)
        self.assertIn("Proportional Billing", r.repo["src/plans.py"])
        self.assertIn("Product updates", r.repo["docs/plans.md"])
        self.assertIn("TIER = 'Team'", r.repo["src/plans.py"])

    def test_out_of_scope_change_stops_the_run(self):
        def greedy(repo, old, new, pb):
            return {p: t.replace(old, new) for p, t in repo.items()}
        r = run(self.failed.repo, self.failed.old, self.failed.new, self.pb, greedy)
        self.assertEqual(r.decision, "stop")

    def test_out_of_scope_deletion_stops_the_run(self):
        def deleter(repo, old, new, pb):
            out = dict(repo)
            del out["CHANGELOG.md"]
            return out
        r = run(self.failed.repo, self.failed.old, self.failed.new, self.pb, deleter)
        self.assertEqual(r.decision, "stop")

    def test_failed_check_escalates(self):
        def lazy(repo, old, new, pb):
            return dict(repo)
        r = run(self.failed.repo, self.failed.old, self.failed.new, self.pb, lazy)
        self.assertEqual(r.decision, "escalate")

    def test_partial_history_corruption_is_caught(self):
        pb_all = self.pb.evolve({"add_locations": ["CHANGELOG.md"]})

        def corrupter(repo, old, new, pb):
            out = AGENT(repo, old, new, pb)
            out["CHANGELOG.md"] = repo["CHANGELOG.md"] + " (edited)"
            return out

        r = run(self.failed.repo, self.failed.old, self.failed.new, pb_all, corrupter)
        self.assertEqual(r.decision, "escalate")
        self.assertTrue(any("history_untouched" in f for f in r.failed))

    def test_blanking_files_fails_good_outcome_and_new_name_applied(self):
        def blanker(repo, old, new, pb):
            return {p: (t if p in pb.allowed else "") for p, t in repo.items()}
        self.assertFalse(good_outcome(self.failed, blanker(self.failed.repo, self.failed.old, self.failed.new, self.pb)))
        pb2 = self.pb.evolve({"add_locations": ["templates/*"], "add_checks": ["new_name_applied"]})
        r = run(self.failed.repo, self.failed.old, self.failed.new, pb2, blanker)
        self.assertEqual(r.decision, "escalate")
        self.assertTrue(any("new_name_applied" in f for f in r.failed))

    def test_stage5_wires_trust_into_requires_approval(self):
        t = Trust(passes=5, runs=5, scope=(self.pb.version, AGENT.model_id))
        r = run(self.failed.repo, self.failed.old, self.failed.new, self.pb, AGENT, trust=t, reversible=True)
        self.assertEqual(r.decision, "accept")
        self.assertFalse(r.requires_approval)
        r_irrev = run(self.failed.repo, self.failed.old, self.failed.new, self.pb, AGENT, trust=t, reversible=False)
        self.assertTrue(r_irrev.requires_approval)


class TestGate(Base):
    def test_scoped_fix_is_approved_and_run_is_correct(self):
        proposal = {"add_locations": ["templates/*"], "add_checks": ["old_name_anywhere", "new_name_applied"]}
        g = review_gate(proposal, self.pb, self.failed, self.cases, AGENT)
        self.assertTrue(g.approved, g.problems)
        r = run(self.failed.repo, self.failed.old, self.failed.new, g.candidate, AGENT)
        self.assertEqual(r.decision, "accept")
        self.assertTrue(good_outcome(self.failed, r.repo))

    def test_overbroad_fix_is_rejected_by_replay(self):
        g = review_gate({"add_locations": ["*"]}, self.pb, self.failed, self.cases, AGENT)
        self.assertFalse(g.approved)
        self.assertTrue(any("history_untouched" in p for p in g.problems))

    def test_fix_that_does_not_fix_the_failure_is_rejected(self):
        g = review_gate({"add_checks": ["old_name_anywhere"]}, self.pb, self.failed, self.cases, AGENT)
        self.assertFalse(g.approved)   # check now fails the failed case, so it escalates

    def test_removing_a_check_is_refused(self):
        g = review_gate({"remove_checks": ["history_untouched"]}, self.pb, self.failed, self.cases, AGENT)
        self.assertFalse(g.approved)
        self.assertIn("may only add", g.problems[0])

    def test_unknown_check_is_rejected_cleanly(self):
        g = review_gate({"add_checks": ["does_not_exist"]}, self.pb, self.failed, self.cases, AGENT)
        self.assertFalse(g.approved)
        self.assertIn("unknown check", g.problems[0])

    def test_noop_proposal_is_rejected(self):
        g = review_gate({"add_locations": ["src/*"]}, self.pb, self.failed, self.cases, AGENT)
        self.assertFalse(g.approved)
        self.assertIn("no-op", g.problems[0])

    def test_escape_during_replay_is_reported_explicitly(self):
        g = review_gate({"add_locations": ["assets/*"]}, self.pb, self.failed, self.cases, AGENT)
        self.assertFalse(g.approved)
        self.assertTrue(any("escape" in p for p in g.problems))

    def test_pass_at_k_rejects_flaky_stochastic_agent(self):
        calls = {"n": 0}

        def flaky(repo, old, new, pb):
            calls["n"] += 1
            if calls["n"] == 2:
                return dict(repo)  # fails on trial 2
            return AGENT(repo, old, new, pb)

        proposal = {"add_locations": ["templates/*"], "add_checks": ["old_name_anywhere"]}
        g = review_gate(proposal, self.pb, self.failed, self.cases, flaky, trials=3)
        self.assertFalse(g.approved)
        self.assertTrue(any("trial 2/3" in p for p in g.problems))


class TestPlaybook(Base):
    def test_save_writes_version_and_changelog(self):
        pb2 = self.pb.evolve({"add_locations": ["templates/*"]})
        pb2.save("test reason")
        reloaded = Playbook.from_dir(self.dir)
        self.assertEqual(reloaded.version, 2)
        self.assertIn("templates/*", reloaded.locations)
        self.assertIn("test reason", (self.dir / "CHANGELOG.md").read_text(encoding="utf-8"))

    def test_evolve_does_not_mutate_the_original(self):
        self.pb.evolve({"add_locations": ["templates/*"]})
        self.assertEqual(self.pb.version, 1)
        self.assertNotIn("templates/*", self.pb.locations)


class TestTrust(unittest.TestCase):
    def test_new_job_needs_approval(self):
        self.assertTrue(needs_approval(True, Trust()))

    def test_earned_after_five_clean_runs(self):
        t = Trust()
        for _ in range(5):
            t.record(True)
        self.assertFalse(needs_approval(True, t))

    def test_irreversible_always_needs_approval(self):
        t = Trust(passes=50, runs=50)
        self.assertTrue(needs_approval(False, t))

    def test_escape_resets_autonomy(self):
        t = Trust(passes=10, runs=10)
        t.reset()
        self.assertTrue(needs_approval(True, t))

    def test_sliding_window_prevents_old_passes_masking_recent_failures(self):
        t = Trust(window=10)
        for _ in range(50):
            t.record(True)
        for _ in range(2):
            t.record(False)
        # Last 10 runs are 8/10 = 80% < 90%
        self.assertTrue(needs_approval(True, t))

    def test_model_swap_resets_autonomy(self):
        t = Trust(passes=10, runs=10, scope=(2, "gpt-4o-mini"))
        self.assertFalse(needs_approval(True, t))
        t.bind(2, "claude-sonnet")
        self.assertTrue(needs_approval(True, t))


class TestLLMAgentAndMetrics(Base):
    def test_llm_agent_reads_skill_and_records_usage(self):
        captured = {}

        def fake_transport(url, headers, payload):
            captured["url"] = url
            captured["system"] = payload["messages"][0]["content"]
            edits = {
                "src/plans.py": "TIER = 'Team'\nPRODUCT_NAME = 'Proportional Billing'",
                "docs/plans.md": "The Team plan includes 10 seats. Product updates ship weekly.",
                "templates/invoice.html": "<p>Plan: Team</p>",
            }
            return {
                "choices": [{"message": {"content": json.dumps(edits)}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 45},
            }

        llm = LLMAgent(model="test-model", api_key="sk-test", transport=fake_transport)
        pb2 = self.pb.evolve({"add_locations": ["templates/*"], "add_checks": ["old_name_anywhere", "new_name_applied"]})
        r = run(self.failed.repo, self.failed.old, self.failed.new, pb2, llm)
        self.assertEqual(r.decision, "accept")
        self.assertTrue(good_outcome(self.failed, r.repo))
        self.assertIn("Rename a plan tier", captured["system"])
        self.assertEqual(llm.last_usage.total_tokens, 165)

    def test_run_ledger_computes_six_metrics(self):
        ledger_path = self.tmp / "runs.jsonl"
        ledger = RunLedger(ledger_path)
        ledger.record_run(RunRecord(1, "model-a", "accept", escaped=True, tokens=100))
        ledger.record_run(RunRecord(2, "model-a", "accept", escaped=False, tokens=120))
        ledger.record_run(RunRecord(2, "model-b", "escalate", escaped=False, tokens=80))
        ledger.record_gate(False)
        ledger.record_gate(True)

        m = ledger.summary(replay_set_size=2)
        self.assertEqual(m["escape_rate"], 0.5)
        self.assertAlmostEqual(m["escalation_rate"], 0.3333, places=4)
        self.assertEqual(m["gate_rejection_rate"], 0.5)
        self.assertEqual(m["replay_set_size"], 2)
        self.assertEqual(m["tokens_per_accepted_run"], 150.0)
        self.assertEqual(m["pass_rate_by_model"], {"model-a": 0.5, "model-b": 0.0})
        self.assertEqual(len(ledger_path.read_text(encoding="utf-8").splitlines()), 5)


if __name__ == "__main__":
    unittest.main()
