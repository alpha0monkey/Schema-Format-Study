"""Offline regression checks. No Ollama requests or project trial outputs."""
import json
import hashlib
import sqlite3
import sys
import tempfile
import unittest
from contextlib import chdir, closing, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import run_experiment as runner
from analyze import summarize
from create_db import populate
from evaluate import evaluate
from questions import QUESTIONS, matches, validate
from schemas import FORMATS, representations


class StudyTests(unittest.TestCase):
    def test_preflight_exercises_backend_without_a_study_prompt(self):
        inventory = {"models": [{"name": runner.MODEL, "digest": "test"}]}
        details = {"details": {"format": "gguf"}}
        loaded = {"model": runner.MODEL, "done": True, "response": ""}
        with patch.object(runner, "request", side_effect=[inventory, details, loaded, {"version": "test"}]) as req:
            self.assertEqual(runner.preflight()["model"], runner.MODEL)
            path, payload = req.call_args_list[2].args
            self.assertEqual(path, "/api/generate")
            self.assertNotIn("prompt", payload)
        failure = runner.OllamaError("HTTP 500", '{"error":"llama-server binary not found"}')
        with patch.object(runner, "request", side_effect=[inventory, details, failure]):
            with self.assertRaisesRegex(runner.OllamaError, "llama-server binary not found"):
                runner.preflight()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.db = self.folder / "fixture.sqlite"
        with closing(sqlite3.connect(self.db)) as db:
            populate(db)

    def test_all_references_pass_production_evaluator(self):
        self.assertEqual(validate(self.db), 20)
        for q in QUESTIONS:
            with self.subTest(q.id):
                result = evaluate(q.sql, q, self.db)
                self.assertTrue(result["matched"], result)

    def test_query_boundaries_and_isolation(self):
        before = self.db.read_bytes()
        cases = [
            ("", "empty response"), ("CREATE TABLE extra(i)", "unsafe query"),
            ("SELECT 1; SELECT 2", "unsafe query"), ("PRAGMA user_version", "unsafe query"),
            ("WITH x AS (SELECT 1) DELETE FROM students", "unsafe query"),
            ("SELECT name FROM sqlite_schema", "unsafe query"),
            ("SELECT * FROM widgets", "wrong table"), ("SELECT FROM students", "syntax error"),
            ("There are 6 students.\nSELECT 6", "unsafe query"),
            ("SELECT 1; -- end\n\nSELECT 2", "unsafe query"),
        ]
        for sql, category in cases:
            with self.subTest(sql):
                result = evaluate(sql, QUESTIONS[2], self.db)
                self.assertFalse(result["executed"])
                self.assertEqual(result["category"], category, result)
        for sql in ["```sql\nSELECT 6;\n```", "WITH x(n) AS (SELECT 6) SELECT n FROM x; -- end"]:
            self.assertTrue(evaluate(sql, QUESTIONS[2], self.db)["matched"])
        self.assertTrue(evaluate("SELECT ';' AS s", QUESTIONS[2], self.db)["executed"])
        self.assertEqual(before, self.db.read_bytes())

    def test_budgets(self):
        with patch("evaluate.SECONDS", -1):
            result = evaluate("SELECT COUNT(*) FROM enrollments a CROSS JOIN enrollments b", QUESTIONS[2], self.db)
            self.assertEqual(result["category"], "timeout")
        with patch("evaluate.ROW_LIMIT", 1):
            result = evaluate("SELECT name FROM students", QUESTIONS[0], self.db)
            self.assertEqual(result["category"], "resource limit")

    def test_qwen_answer_boundary(self):
        q = QUESTIONS[2]
        for prefix in ("Okay, checking the count.", "<think>Checking the count."):
            with self.subTest(prefix):
                reply = prefix + "\n</think>\n\nSELECT 6;"
                self.assertTrue(evaluate(reply, q, self.db)["matched"])
        for reply in ("Okay, checking.\nSELECT 6", "Okay.\n</think>\nSELECT 6; SELECT 7",
                      "Okay.\n</think>\nDELETE FROM students", "Okay.\n</think>\n</think>\nSELECT 6",
                      "SELECT 7;\n</think>\nSELECT 6", "<think>Checking the count."):
            with self.subTest(reply):
                self.assertFalse(evaluate(reply, q, self.db)["executed"])

    def test_comparison(self):
        q = QUESTIONS[0]
        self.assertTrue(matches(q, q.expected[::-1] + q.expected[:1], 1))
        self.assertFalse(matches(QUESTIONS[6], QUESTIONS[6].expected[::-1], 1))
        self.assertFalse(matches(QUESTIONS[2], [("6",)], 1))
        self.assertFalse(matches(QUESTIONS[2], [(6,)], 2))
        self.assertFalse(matches(QUESTIONS[2], [(6.00001,)], 1))

    def test_run_with_relative_output_directory(self):
        out = Path("results/trial-01")
        q = QUESTIONS[2]
        reply = {"model": runner.MODEL, "response": q.sql, "done": True}
        with (chdir(self.folder), redirect_stdout(StringIO()),
              patch.object(runner, "DATABASE", self.db), patch.object(runner, "QUESTIONS", [q]),
              patch.object(runner, "request", return_value=reply) as request):
            runner.run(out, {"model": runner.MODEL})
            log = (out / "runs.jsonl").read_text()
            records = [json.loads(line) for line in log.splitlines()]
            self.assertEqual(len(records), len(FORMATS))
            self.assertTrue(all(record["matched"] for record in records))
            with self.assertRaisesRegex(FileExistsError, "Choose a new directory"):
                runner.run(out, {"model": runner.MODEL})
            self.assertEqual(request.call_count, len(FORMATS))
            self.assertEqual((out / "runs.jsonl").read_text(), log)

    def test_prompt_invariance_and_partial_report(self):
        schemas = representations()
        q = QUESTIONS[2]
        prompts = {runner.prompt_for(q, schema).replace(schema, "<SCHEMA>") for schema in schemas.values()}
        self.assertEqual(len(prompts), 1)
        reply = {"model": runner.MODEL, "response": "SELECT 6", "done": True}
        with patch.object(runner, "request", return_value=reply) as request:
            good = runner.run_one(q, "json", schemas["json"], self.db)
            self.assertEqual(request.call_args.args[1]["options"]["temperature"], 0)
        with patch.object(runner, "request", side_effect=runner.OllamaError("offline")):
            failed = runner.run_one(q, "yaml", schemas["yaml"], self.db)
        self.assertEqual(good["raw_response"], reply)
        manifest = {"formats": FORMATS, "question_ids": [item.id for item in QUESTIONS]}
        (self.folder / "manifest.json").write_text(json.dumps(manifest))
        (self.folder / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in (good, failed)))
        report = summarize(self.folder)
        self.assertEqual((report["planned_runs"], report["attempted_runs"], report["complete_triplets"]), (60, 2, 0))
        self.assertEqual(report["by_format"]["json"]["valid_sql_pct"], 100)
        self.assertIsNone(report["by_format"]["yaml"]["valid_sql_pct"])
        self.assertIn("Q03,not run,match,ollama error", (self.folder / "paired.csv").read_text())

        snapshot = self.folder / "university.sqlite3"
        snapshot.write_bytes(self.db.read_bytes())
        manifest["database_sha256"] = hashlib.sha256(snapshot.read_bytes()).hexdigest()
        (self.folder / "manifest.json").write_text(json.dumps(manifest))
        good.update(executed=False, matched=False, category="unsafe query")
        good["raw_response"]["response"] = "Okay, counting.\n</think>\nSELECT 6;"
        original = "".join(json.dumps(r) + "\n" for r in (good, failed))
        (self.folder / "runs.jsonl").write_text(original)
        replay = summarize(self.folder, rescore=True)
        self.assertEqual(replay["by_format"]["json"]["matched"], 1)
        self.assertEqual(replay["by_format"]["yaml"]["error_counts"], {"ollama error": 1})
        self.assertEqual((self.folder / "runs.jsonl").read_text(), original)
