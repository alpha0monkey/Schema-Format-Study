"""Run one paired trial through local Ollama, or check model availability only."""
import argparse
import hashlib
import http.client
import itertools
import json
import platform
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from create_db import DATABASE, ROOT
from evaluate import evaluate
from questions import QUESTIONS, validate
from schemas import FORMATS, representations

MODEL = "qwen3:4b"
OPTIONS = {"temperature": 0, "seed": 42, "num_ctx": 4096, "num_predict": 512}
INSTRUCTIONS = (
    "Answer the question using the supplied SQLite schema. Return only one read-only "
    "SELECT query. Return the requested columns in the requested order. "
    "Do not include explanations or code fences."
)
DEFAULT_OUT = ROOT / "results/trial-01"


def utc():
    return datetime.now(timezone.utc).isoformat()


class OllamaError(Exception):
    def __init__(self, detail, body=None):
        if body:
            try:
                parsed = json.loads(body)
            except (ValueError, RecursionError):
                parsed = None
            if isinstance(parsed, dict) and isinstance(parsed.get("error"), str):
                detail = f"{detail}: {' '.join(parsed['error'].split())[:800]}"
        super().__init__(detail)
        self.body = body


def request(path, payload=None, timeout=10):
    # Direct numeric loopback. HTTPConnection neither uses env proxies nor follows redirects.
    body = None
    try:
        with closing(http.client.HTTPConnection("127.0.0.1", 11434, timeout=timeout)) as conn:
            data = json.dumps(payload).encode() if payload is not None else None
            conn.request("POST" if data else "GET", path, body=data, headers={"Content-Type": "application/json"})
            response = conn.getresponse()
            body = response.read(4_000_001).decode("utf-8", errors="replace")
            if len(body.encode("utf-8")) > 4_000_000:
                raise OllamaError("Ollama response exceeded the size limit")
            if response.status != 200:
                raise OllamaError(f"Ollama returned HTTP {response.status}", body)
        obj = json.loads(body)
        if not isinstance(obj, dict) or "error" in obj:
            raise OllamaError("Unexpected Ollama response", body)
        return obj
    except (OSError, http.client.HTTPException, ValueError, RecursionError) as exc:
        raise OllamaError(f"{path}: {exc}", body) from exc


def preflight():
    models = request("/api/tags").get("models")
    if not isinstance(models, list):
        raise OllamaError("Malformed model inventory")
    found = next((m for m in models if isinstance(m, dict) and m.get("name") == MODEL), None)
    if not found or not found.get("digest"):
        raise OllamaError(f"Local inventory is missing {MODEL} or its digest")
    info = request("/api/show", {"model": MODEL})
    if any(item.get(key) for item in (found, info) for key in ("remote_host", "remote_model")):
        raise OllamaError("The installed tag points to a remote model")
    if not isinstance(info.get("details"), dict) or info["details"].get("format") != "gguf":
        raise OllamaError("Unable to verify local GGUF model weights")
    # An empty prompt preloads the weights and exercises the inference backend.
    loaded = request("/api/generate", {"model": MODEL, "stream": False, "options": OPTIONS}, timeout=300)
    if loaded.get("done") is not True or loaded.get("model") != MODEL:
        raise OllamaError(f"Ollama did not confirm loading {MODEL}")
    try:
        version = request("/api/version").get("version")
    except OllamaError:
        version = None
    return {"model": MODEL, "digest": found["digest"], "details": info["details"], "ollama_version": version}


def prompt_for(question, schema):
    return f"{INSTRUCTIONS}\n\nSchema\n{schema}\n\nQuestion\n{question.text}"


def run_one(question, fmt, schema, database):
    prompt = prompt_for(question, schema)
    record = {"question_id": question.id, "format": fmt, "model": MODEL, "started_utc": utc(),
              "prompt": prompt, "ordered": question.ordered, "reference_sql": question.sql,
              "expected_rows": question.expected, "raw_response": None, "raw_error_body": None,
              "generated": False}
    try:
        reply = request("/api/generate", {"model": MODEL, "prompt": prompt, "options": OPTIONS,
                                          "stream": False, "think": False}, timeout=300)
        record["raw_response"] = reply
        raw = reply.get("response")
        if reply.get("done") is not True or reply.get("model") != MODEL or not isinstance(raw, str):
            raise OllamaError("Incomplete or malformed generation envelope, or unexpected model")
        record["generated"] = bool(raw.strip())
        record.update(evaluate(raw, question, database))
    except OllamaError as exc:
        record.update(sql=None, executed=False, matched=False, rows=None, columns=None,
                      category="ollama error", detail=str(exc), raw_error_body=exc.body)
    record["finished_utc"] = utc()
    return record


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(out, model):
    out = out.absolute()
    validate(DATABASE)
    try:
        out.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise FileExistsError(f"{out} already exists. Choose a new directory with --out.") from exc
    # Freeze the source fixture for the whole trial, also if the original is regenerated later.
    snapshot = out / DATABASE.name
    with closing(sqlite3.connect(DATABASE.as_uri() + "?mode=ro", uri=True)) as src:
        with closing(sqlite3.connect(snapshot)) as dst:
            src.backup(dst)
    validate(snapshot)
    schemas = representations()
    metadata = {**model, "started_utc": utc(), "settings": OPTIONS, "stream": False, "think": False,
                "endpoint": "http://127.0.0.1:11434", "python": platform.python_version(),
                "sqlite": sqlite3.sqlite_version, "platform": platform.platform(),
                "database_sha256": digest(snapshot), "source_sha256": {
                    p.name: digest(p) for p in sorted((ROOT / "src").glob("*.py"))},
                "question_ids": [q.id for q in QUESTIONS], "formats": FORMATS,
                "planned_runs": len(QUESTIONS) * len(FORMATS)}
    (out / "manifest.json").write_text(json.dumps(metadata, indent=2) + "\n")
    orders = list(itertools.permutations(FORMATS))
    with (out / "runs.jsonl").open("x", encoding="utf-8") as log:
        for i, question in enumerate(QUESTIONS):
            for fmt in orders[i % len(orders)]:
                record = run_one(question, fmt, schemas[fmt], snapshot)
                log.write(json.dumps(record, allow_nan=False) + "\n")
                log.flush()
                status = record["category"]
                if status == "ollama error":
                    status = f"{status}: {record['detail']}"
                print(question.id, fmt, status, flush=True)
    print(f"Saved {metadata['planned_runs']} attempts in {out}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--check", action="store_true", help="verify the model without generating SQL")
    actions.add_argument("--run", action="store_true", help="make 60 generation attempts")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="new trial directory")
    args = parser.parse_args()
    try:
        model = preflight()
        if args.check:
            print(json.dumps(model, indent=2))
        else:
            run(args.out, model)
    except (OllamaError, sqlite3.Error, OSError, ValueError) as exc:
        sys.exit(f"Experiment setup failed: {exc}")


if __name__ == "__main__":
    main()
