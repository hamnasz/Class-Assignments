"""Run with:  python -m unittest discover -s tests -v"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from patterns import p1_workload_distribution as p1
from patterns import p2_resource_pooling as p2
from patterns import p34_scaling as p34
from patterns import p5_cloud_bursting as p5
from patterns import p6_redundant_storage as p6


class LoadBalancer(unittest.TestCase):
    def setUp(self):
        self.servers = [p1.Backend(f"s{i}", work=0) for i in range(3)]

    def tearDown(self):
        for s in self.servers:
            s.kill()

    def test_round_robin_is_even(self):
        lb = p1.LoadBalancer(self.servers, health_checks=False)
        for _ in range(30):
            self.assertEqual(lb.forward("/apply"), 200)
        lb.stop()
        self.assertEqual([s.served for s in self.servers], [10, 10, 10])

    def test_retry_hides_a_dead_server(self):
        lb = p1.LoadBalancer(self.servers, health_checks=False, retries=1)
        self.servers[0].kill()
        self.assertTrue(all(lb.forward("/apply") == 200 for _ in range(12)))
        lb.stop()

    def test_all_servers_down_gives_502(self):
        lb = p1.LoadBalancer(self.servers, health_checks=False, retries=2)
        for s in self.servers:
            s.kill()
        self.assertEqual(lb.forward("/apply"), 502)
        lb.stop()


class Pooling(unittest.TestCase):
    def test_pool_needs_less_than_dedicated(self):
        r = p2.dedicated_vs_pool()
        self.assertLess(r["pooled_vcpu"], r["dedicated_vcpu"])

    def test_shares_never_exceed_capacity_or_request(self):
        ask = {"a": 10, "b": 90, "c": 500}
        got = p2.guaranteed_shares(ask, 100, {"a": 30, "b": 40, "c": 30})
        self.assertLessEqual(sum(got.values()), 100 + 1e-6)
        self.assertTrue(all(got[s] <= ask[s] + 1e-9 for s in ask))
        self.assertEqual(got["a"], 10)


class Scaling(unittest.TestCase):
    def test_every_request_is_accounted_for(self):
        r = p34.run()
        for group in ("scalability", "elasticity"):
            for case in r[group].values():
                self.assertAlmostEqual(case["ledger_error"], 0, delta=1)

    def test_instance_limits(self):
        s = p34.simulate(p34.deadline_day(), p34.elastic)["series"]
        self.assertGreaterEqual(min(s), p34.MIN_N)
        self.assertLessEqual(max(s), p34.MAX_N)


class Bursting(unittest.TestCase):
    def test_guarded_policy_keeps_sensitive_jobs_home(self):
        r = p5.simulate(p5.make_jobs(), p5.burst_guarded)
        self.assertEqual(r["sensitive_jobs_sent_out"], 0)
        self.assertLessEqual(r["public_cloud_cost_usd"], p5.BUDGET)

    def test_budget_is_a_hard_limit(self):
        self.assertFalse(p5.burst_guarded({"portable": True}, 99, p5.BUDGET, 0.01))


class Storage(unittest.TestCase):
    def test_write_needs_two_zones(self):
        with tempfile.TemporaryDirectory() as t:
            s = p6.ReplicatedStore(t + "/x")
            s.zones[0].rmdir()
            s.zones[1].rmdir()
            with self.assertRaises(IOError):
                s.put("f", b"data")

    def test_corrupt_copy_is_repaired(self):
        with tempfile.TemporaryDirectory() as t:
            s = p6.ReplicatedStore(t + "/x")
            s.put("f", b"data")
            (s.zones[0] / "f").write_bytes(b"dXta")
            self.assertEqual(s.get("f"), b"data")
            self.assertEqual((s.zones[0] / "f").read_bytes(), b"data")

    def test_parity_rebuilds_any_part(self):
        d = b"digital library!!"
        for lost in range(3):
            parts = list(p6.split_with_parity(d))
            parts[lost] = None
            self.assertEqual(p6.rebuild(*parts, len(d)), d)


if __name__ == "__main__":
    unittest.main()
