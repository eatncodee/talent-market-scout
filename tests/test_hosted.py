import unittest
from unittest.mock import Mock, patch

from langchain.tools import tool

from scout.hosted import BUDGET, TAKE, TTL, HostedRuns, LimitReached, StoreUnavailable
from scout.jobs import Page
from test_scout import OfflineModel, posting


class TestRedis:
    def __init__(self):
        self.data = {}
        self.block = False
        self.expiries = []

    def call(self, command, *args):
        if command == "SET":
            key, value, ex, ttl, nx = args
            assert (ex, nx) == ("EX", "NX")
            assert key not in self.data
            self.data[key] = value
            self.expiries.append(ttl)
            return "OK"
        if command == "EVAL" and args[0] == BUDGET:
            return 0 if self.block else 1
        if command == "EVAL" and args[0] == TAKE:
            return self.data.pop(args[-1], None)
        raise AssertionError(args)


class HostedTests(unittest.TestCase):
    def setUp(self):
        self.redis = TestRedis()
        self.model = OfflineModel()
        self.calls = []

        @tool
        def jobs(title: str, location: str, country: str, days: int):
            """Return controlled jobs."""
            self.calls.append(title)
            return Page(postings=[posting(i) for i in range(30)], skipped=0).model_dump(mode="json")

        self.jobs = jobs

    def worker(self):
        return HostedRuns(self.model, self.redis, "test.example", self.jobs)

    def test_new_worker_resumes_same_graph_and_cannot_replay(self):
        first = self.worker().advance("Engineer, Texas", client="test")
        self.assertIn("Which discipline", first["questions"][0])
        self.assertEqual(self.calls, [])
        result = self.worker().advance("Data analyst, Austin", first["ticket"], client="test")
        self.assertEqual(result["brief"]["clarifications"][0]["answer"], "Data analyst, Austin")
        self.assertEqual(len(result["brief"]["sources"]), 30)
        self.assertEqual(self.calls, ["Data analyst"])
        self.assertEqual(self.redis.expiries, [TTL])
        with self.assertRaisesRegex(ValueError, "expired or was already answered"):
            self.worker().advance("Data analyst, Austin", first["ticket"], client="test")
        self.assertEqual(self.calls, ["Data analyst"])

    def test_two_vague_answers_across_workers_never_search(self):
        step = self.worker().advance("Engineer, Texas", client="test")
        step = self.worker().advance("Not sure", step["ticket"], client="test")
        with self.assertRaisesRegex(ValueError, "still unclear"):
            self.worker().advance("Not sure", step["ticket"], client="test")
        self.assertEqual(self.calls, [])

    def test_cap_precedes_model_calls_and_storage_failure_does_not_bypass_it(self):
        self.redis.block = True
        with self.assertRaises(LimitReached):
            self.worker().advance("Data analyst, Austin", client="test")
        with patch.object(self.redis, "call", Mock(side_effect=StoreUnavailable)):
            with self.assertRaises(StoreUnavailable):
                self.worker().advance("Data analyst, Austin", client="test")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.model.batch_sizes, [])
