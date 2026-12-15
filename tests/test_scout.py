import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError

from langchain.tools import tool
from langgraph.types import Command

from scout import __main__ as cli
from scout.brief import annual_pay, markdown
from scout.graph import ModelError, build_graph, initial_state
from scout.jobs import Page, Posting, SearchError, parse_page, search_jobs
from scout.models import Batch, Intake, MarketBrief, Query, Reading


def posting(i, snippet="Postgres and PostgreSQL. SQL. USD 40–50/hour."):
    return Posting(id=str(i), title="Data analyst", url=f"https://example.org/jobs/{i}",
                   company=f"Company {i % 8}", location="Austin", snippet=snippet,
                   created=datetime.now(timezone.utc))


class OfflineModel:
    def __init__(self):
        self.searches = 0
        self.batch_sizes = []
        self.invalid = False

    def with_structured_output(self, schema):
        def respond(messages):
            data = json.loads(messages[-1][1])
            if schema is Intake:
                vague = data["request"] == "Engineer, Texas" and (
                    not data["answers"] or "Austin" not in data["answers"][-1]["answer"])
                return Intake(role="Data analyst", location="Austin", country="us", currency="USD",
                              constraints=[], questions=["Which discipline and city?"] if vague else [])
            group = data["jobs"]
            self.batch_sizes.append(len(group))
            return Batch(postings=[Reading(id=j["id"], relevant=j["title"] == "Data analyst",
                                           skills=["Postgres", "PostgreSQL", "SQL", "Imaginary"])
                                   for j in group if not self.invalid])
        return SimpleNamespace(invoke=respond)

    def bind_tools(self, tools, tool_choice):
        def choose(messages):
            self.searches += 1
            return SimpleNamespace(tool_calls=[{"name": tool_choice, "args": dict(
                title="Data analyst", location="Austin", country="us", days=30 * self.searches)}])
        return SimpleNamespace(invoke=choose)


class GraphTests(unittest.TestCase):
    def setUp(self):
        self.model = OfflineModel()
        self.pages = []
        self.calls = []
        self.config = {"configurable": {"thread_id": "offline"}}

        @tool
        def jobs(title: str, location: str, country: str, days: int):
            """Return a local page."""
            self.calls.append(Query(title=title, location=location, country=country, days=days))
            result = self.pages.pop(0)
            if isinstance(result, Exception):
                raise result
            return Page(postings=result, skipped=0).model_dump(mode="json")

        self.graph = build_graph(self.model, jobs)

    def run_request(self, request="Data Analyst, Austin"):
        return self.graph.invoke(initial_state(request), self.config)

    def test_outlook_schema_matches_the_three_allowed_labels(self):
        outlook = MarketBrief.model_json_schema()["properties"]["outlook"]
        self.assertCountEqual(outlook["enum"], ["Favourable", "Competitive", "Hard to fill"])

    def test_outlook_thresholds_with_enough_evidence(self):
        for employers, recent, expected in [
            (2, 4, "Favourable"),
            (4, 4, "Competitive"),
            (2, 5, "Competitive"),
            (10, 14, "Competitive"),
            (9, 15, "Competitive"),
            (10, 15, "Hard to fill"),
        ]:
            with self.subTest(employers=employers, recent=recent):
                jobs = [posting(i) for i in range(30)]
                for i, job in enumerate(jobs):
                    job.company = f"Company {i % employers}"
                    if i >= recent:
                        job.created = datetime(2020, 1, 1, tzinfo=timezone.utc)
                self.model.searches = 0
                self.pages = [jobs]
                config = {"configurable": {"thread_id": f"{employers}-{recent}"}}
                brief = self.graph.invoke(initial_state("Data Analyst, Austin"), config)["brief"]
                self.assertEqual(brief.outlook, expected)
                self.assertNotIn("Low confidence", brief.outlook_reason)

    def test_clear_request_batches_and_merges_all_postings(self):
        self.pages = [[posting(i) for i in range(201)]]
        brief = self.run_request()["brief"]
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.model.batch_sizes, [20] * 10 + [1])
        self.assertEqual(brief.annual_salary_band, (93600, 93600))
        self.assertEqual(set(brief.top_skills), {"PostgreSQL", "SQL"})
        self.assertEqual(len(brief.sources), 201)
        skill = next(i for i in brief.insights if i.finding.startswith("PostgreSQL"))
        self.assertEqual(skill.count, 201)

    def test_resume_same_thread_then_retry_twice(self):
        self.pages = [[posting(1)], [posting(1), posting(2)], []]
        paused = self.run_request("Engineer, Texas")
        self.assertTrue(paused["__interrupt__"])
        self.assertFalse(self.calls)
        brief = self.graph.invoke(Command(resume="Data analysis in Austin"), self.config)["brief"]
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(brief.clarifications[0].answer, "Data analysis in Austin")
        self.assertEqual(set(brief.sources), {"1", "2"})
        self.assertEqual(brief.outlook, "Competitive")
        self.assertIn("fewer than five relevant ads", brief.outlook_reason)
        self.assertEqual(self.model.batch_sizes, [1, 1])
        self.assertIsNone(brief.annual_salary_band)

    def test_salary_quartiles_use_the_combined_sample(self):
        values = [40, 50, 60, 70, 80, 90, 100]
        self.pages = [[posting(i, f"USD {v}k/year") for i, v in enumerate(values[:5])],
                      [posting(i, f"USD {v}k/year") for i, v in enumerate(values[5:], 5)], []]
        brief = self.run_request()["brief"]
        self.assertEqual(brief.annual_salary_band, (55000, 85000))
        finding = next(i for i in brief.insights if i.finding.startswith("Median annual pay"))
        self.assertIn("70,000", finding.finding)
        self.assertEqual(finding.count, 7)
        self.assertEqual(brief.sources["6"].annual_midpoint, 100000)

    def test_single_employer_pay_is_reported_without_recommending_a_market_band(self):
        self.pages = [[posting(i).model_copy(update={"company": "One recruiter"}) for i in range(30)]]
        brief = self.run_request()["brief"]
        self.assertTrue(any("Median annual pay" in insight.finding for insight in brief.insights))
        self.assertIsNone(brief.annual_salary_band)
        self.assertEqual(brief.outlook, "Competitive")
        self.assertIn("fewer than two named employers", brief.outlook_reason)
        self.assertTrue(any("two named employers" in note for note in brief.run_notes))

    def test_vague_answers_stop_before_fetch(self):
        self.run_request("Engineer, Texas")
        for _ in range(2):
            state = self.graph.invoke(Command(resume="Unsure"), self.config)
        self.assertIn("unclear", state["error"])
        self.assertFalse(self.calls)

    def test_provider_failure_distinct_from_empty_market(self):
        self.pages = [SearchError("HTTP 429")]
        state = self.run_request()
        self.assertEqual(state["error"], "HTTP 429")
        self.assertNotIn("brief", state)

    def test_later_outage_preserves_partial_results(self):
        self.pages = [[posting(1)], SearchError("HTTP 429")]
        brief = self.run_request()["brief"]
        self.assertIn("HTTP 429", brief.run_notes)
        self.assertEqual(set(brief.sources), {"1"})

    def test_irrelevant_results_do_not_meet_search_target(self):
        self.pages = [[posting(i).model_copy(update={"title": "Civil engineer"}) for i in range(35)], [], []]
        brief = self.run_request()["brief"]
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(brief.sources, {})
        self.assertIsNone(brief.annual_salary_band)
        self.assertEqual(brief.model_dump(mode="json")["outlook"], "Competitive")
        self.assertIn("no relevant ads", brief.outlook_reason)
        self.assertTrue(all(item.confidence == "Low" for item in brief.insights))
        self.assertIn("Sample fell below the target of 30.", brief.run_notes)
        self.assertIn("Pay coverage: N/A (no relevant ads).", markdown(brief))
        self.assertIn(f"Hiring outlook — Competitive.** {brief.outlook_reason}", markdown(brief))
        self.assertIn("Low confidence", brief.outlook_reason)

    def test_invalid_model_ids_get_one_retry(self):
        self.pages = [[posting(1)]]
        self.model.invalid = True
        with self.assertRaises(ModelError):
            self.run_request()
        self.assertEqual(self.model.batch_sizes, [1, 1])

    def test_cli_writes_equivalent_outputs_after_pause(self):
        self.pages = [[posting(i) for i in range(30)]]
        with tempfile.TemporaryDirectory() as root:
            out = Path(root) / "run"
            args = ["scout", "Engineer, Texas", "--out", str(out)]
            env = dict.fromkeys(["GEMINI_API_KEY", "ADZUNA_APP_ID", "ADZUNA_APP_KEY"], "offline")
            with (patch.dict("os.environ", env), patch("sys.argv", args),
                  patch.object(cli, "ChatGoogleGenerativeAI"), patch.object(cli, "build_graph", return_value=self.graph),
                  patch("builtins.input", return_value="Data analyst, Austin"),
                  redirect_stdout(StringIO()) as stdout, redirect_stderr(StringIO())):
                cli.main()
            data = json.loads((out / "brief.json").read_text())
            md = (out / "brief.md").read_text()
            self.assertIn("Which discipline", stdout.getvalue())
            self.assertIn(data["summary"], md)
            self.assertIn(data["clarifications"][0]["answer"], md)


class ProviderTests(unittest.TestCase):
    def test_pay_units_currency_and_incomplete_ranges(self):
        for text, expected in [("USD 100k–120k/year", 110000), ("$50/hr", 104000),
                               ("USD 6,000 per month", 72000), ("GBP 50/hour", None),
                               ("up to USD 60/hour", None), ("USD 60–50/hour", None),
                               ("USD 2000", None), ("Pay competitive", None)]:
            with self.subTest(text=text):
                self.assertEqual(annual_pay(posting(1, text), "us", "USD"), expected)

    def test_public_source_url_excludes_provider_tracking(self):
        job = Posting(id="7", title="Analyst", url=(
            "https://example.org/details/7?ref=job&utm_source=client&utm_medium=api&app_key=private"
        ))
        self.assertEqual(job.url, "https://example.org/details/7?ref=job")

    def test_page_drops_broken_rows_and_predicted_pay(self):
        row = dict(id="101", title="Analyst", redirect_url="https://example.org/101",
                   salary_min=100000, salary_is_predicted="1", created="bad date")
        page = parse_page({"results": [row, {}]})
        self.assertEqual(page.skipped, 1)
        self.assertFalse(page.postings[0].has_advertised_pay)
        self.assertIsNone(page.postings[0].created)

    def test_transport_errors_do_not_leak_credentials(self):
        for error in [TimeoutError(), HTTPError("secret", 429, "limited", {}, None)]:
            with (self.subTest(error=type(error)), patch.dict("os.environ", ADZUNA_APP_ID="secret", ADZUNA_APP_KEY="secret"),
                  patch("scout.jobs.urlopen", side_effect=error), self.assertRaises(SearchError) as raised):
                search_jobs.invoke(dict(title="Analyst", location="Austin", country="us", days=30))
            self.assertNotIn("secret", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
