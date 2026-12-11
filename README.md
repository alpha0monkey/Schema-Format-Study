# Does Schema Format Matter? A Small Study of Qwen3 for Text-to-SQL

Does giving a local model the same university database schema as Markdown, JSON, or YAML change its ability to generate SQL that answers a question? This paired study uses one model, one SQLite database, and 20 questions. Each question appears once in each format, for 60 planned generation attempts.

## Relationship to the paper

Damon McMillan's *Structured Context Engineering for File-Native Agentic Systems* asks whether schema format affects SQL accuracy for file-native agents (R2). Its core experiment includes four formats and compares on-demand file retrieval with a baseline that embeds the full schema in the prompt. The main R2 results concern the file-agent condition. This small adaptation takes the format question and uses the prompt-baseline delivery method for all three conditions. It compares executed answers with reference results. The original uses a Jaccard threshold of 0.9. Here an answer must match exactly, including order when requested. The paper's Qwen model was Qwen3-32B. This study uses Qwen3-4B. [McMillan, §§3.2–3.7 and 4.2 (2026)](https://arxiv.org/pdf/2602.05447)

The scope is a single direct-prompt comparison. The paper's TOON condition, file tools, model tiers, TPC-DS-derived query patterns, navigation and scaling experiments are outside this study.

## Setup and checks

Run these commands from the project root on Linux with Python 3.11 or newer, SQLite-enabled Python, and an Ollama installation with the local model already pulled. The Python requirements use only the standard library. Setup works offline.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --no-index -r requirements.txt
python src/create_db.py
python src/questions.py
python -m unittest discover -s tests -v
python src/run_experiment.py --check
```

The database command accepts an existing byte-identical fixture. If a different file occupies the path, move it aside before rebuilding. The question command should print `Validated 20 reference queries against their answer keys.` The tests use temporary fixtures and scripted responses.

The last command contacts only Ollama at `127.0.0.1:11434`. It checks the exact model tag, digest, local GGUF metadata, and server version when available. It also preloads the model with an empty request so a missing inference backend fails before a trial directory is created. It sends zero study prompts. If the service is stopped, start it in another terminal with `ollama serve`, then rerun the check. If the shell reports a socket permission error, run the check in a terminal with loopback access. The runner requires an installed local model and supports neither a remote URL nor a model download.

## Run and analyze

After a successful check, the following command starts the full 60-attempt trial. It validates the references again and creates a new directory. Choose a different directory name for a subsequent independent trial.

```sh
python src/run_experiment.py --run --out results/trial-01
python src/analyze.py results/trial-01
```

For the optional SVG figure, use the following analysis command on a system with gnuplot on PATH.

```sh
python src/analyze.py results/trial-01 --plot
```

To apply the current extractor to answers logged by an earlier or still-running process, rescore the saved replies against the trial snapshot. Repeat after the trial finishes to include every answer. This command writes corrected per-attempt scores, paired outcomes, summary and optional plot under `rescored/` and makes zero model requests.

```sh
python src/analyze.py results/trial-02 --rescore --plot
```

## Experimental design

- **Fixture.** Fixed records specify 5 departments, 20 students, 10 courses and 40 enrollments. They include cross-department enrollments, ties, ungraded work, two unenrolled students and a course with no enrollments. There is no random sampling during database creation.
- **Questions and answers.** Each entry in `src/questions.py` has a stable ID, question, reference SQL, literal expected rows and an ordering flag. The set covers filters, counts, grouping, extrema, averages, joins, missing relationships, sorting, limits and subqueries. Validation executes each reference against the fixture and checks the separate answer literal.
- **Schema control.** The DDL and the three renderings share one ordered catalog. Every format includes the same tables, columns, types, constraints, relationships and descriptions. The only change in the prompt for a given question is the schema text. The reference SQL and expected rows are available to the evaluator only.
- **Generation.** Each request to local Ollama is independent, with the full schema inline and the same instructions to return one SQLite SELECT. The runner uses `qwen3:4b`, temperature 0, seed 42, a 4,096-token context, a 512-token output cap, a request to disable thinking and non-streaming replies. It cycles through the six permutations of format order across question IDs. There are no retries or follow-up corrections.
- **Comparison.** For the 16 unordered questions, sets of complete row tuples must agree. For Q07, Q15, Q16 and Q20, ordered lists must agree, including multiplicity. Column count and position matter. Column aliases do not affect the score. Text, NULL and blobs retain their types. Exact numeric equality permits 6 and 6.0 to agree. There is no automatic rounding, string coercion, whitespace cleanup of cell values or floating-point tolerance. Q08 explicitly requests rounding in SQL.

## Evaluation safeguards

Before generation, the runner snapshots the validated fixture for the trial. Each answer executes on a fresh in-memory backup of that snapshot. Both source connections use SQLite read-only mode. The evaluation connection uses `PRAGMA query_only = ON`, disables trusted schema features, and authorizes reads of study tables and an allowlist of SQL functions.

Qwen can place reasoning in the response text even when the request sets `think: false`. For a leading thinking block or a recognized prose introduction, the extractor requires one standalone closing `</think>` marker and evaluates the complete suffix. A missing or ambiguous boundary fails extraction. The extractor accepts a whole plain query or a single whole-answer SQL, SQLite or unlabelled code fence. It permits a CTE leading to SELECT, checks statement separators outside quoted text and comments, and uses SQLite's single-statement execute API. Prose, writes, multiple statements and unauthorized operations fail evaluation. The evaluator bounds SQL size and complexity, SQLite heap usage, and returned rows and cell data. A progress handler checks a two-second deadline every 500 VM instructions. Ollama requests have a separate 300-second socket timeout. Safety limits can reject otherwise executable SQL.

## Outputs and interpretation

Each trial has its own directory. The following files allow inspection and rescoring.

| File | Contents |
| --- | --- |
| `manifest.json` | Model tag and digest, model details, server version if available, generation settings, UTC start time, platform, Python/SQLite versions, database and source hashes, planned question IDs and formats |
| `university.sqlite3` | Trial snapshot of the database |
| `runs.jsonl` | One flushed record per attempted question and format with UTC timestamps, exact prompt, raw generation response or available error body, extracted SQL, reference SQL, expected/actual rows, column names and outcome |
| `summary.json` | Planned and attempted counts, distinct questions attempted, complete triplets, per-format counts, rates and error frequencies |
| `paired.csv` | One row per question, with the Markdown, JSON and YAML outcome side by side |
| `comparison.svg` | Optional chart of execution accuracy and valid SQL rate |

**Execution accuracy** is the percentage of attempted runs that return the expected answer. **Valid SQL rate** is the percentage of nonempty generated answers that pass extraction and execute to completion within the evaluator's limits. Prose and unsafe statements in a nonempty answer count against this rate. Empty replies and transport failures count against execution accuracy. The report also gives successful executions per attempted run so all three counts can be reconciled. Undefined percentages are JSON null.

Analysis can read an interrupted trial through its last complete saved record. Missing question-format cells are marked `not run` and excluded from the rate denominators. Compare complete triplets when interpreting differences across formats. Rerunning analysis regenerates the derived report files in the same trial directory.

The log distinguishes SQLite-reported syntax errors, unknown tables or columns, timeouts, safety rejections, resource limits, empty responses and Ollama failures. Executable answers with incorrect rows receive `other/needs review`. To investigate possible wrong joins, filters or aggregations, compare that record's SQL and rows with its reference. A row mismatch alone cannot identify the cause.

## Limitations

Twenty hand-authored questions on one fixture give a descriptive comparison. A single answer changes a format's complete-trial accuracy by five percentage points. Different SQL can coincide on these data, and set comparison discards duplicate rows on unordered questions. A single rendering per format also bundles syntax with layout and tokenization. One generation per cell gives no estimate of within-model variability. Temperature zero and a seed help repeatability, but changes in weights, Ollama, hardware or SQLite can affect outcomes. The study supports claims only about this configuration and question bank.

## Results

**Trial 02.** Local Qwen3-4B produced 60 nonempty replies across 20 paired questions. After applying the same corrected extractor to every saved reply, all three formats answered the same six questions correctly. No question changed outcome across formats.

| Schema format | Correct answers | Execution accuracy | Valid SQL rate |
| --- | ---: | ---: | ---: |
| Markdown | 6/20 | 30% | 30% |
| JSON | 6/20 | 30% | 30% |
| YAML | 6/20 | 30% | 30% |

The six matches were Q01, Q02, Q03, Q05, Q07 and Q09. All 18 queries that reached SQLite returned the expected rows. For the other 42 replies, Ollama recorded `done_reason=length` at exactly 512 generated tokens. Each ended before the closing thinking marker, so the evaluator could not identify a final SQL answer. These attempts count as response-format failures.

This trial found no observed difference between formats under the 512-token output limit. Truncation prevented evaluation of a final query on 14 of the 20 questions in every format. Whether the formats differ when the model has enough room to finish those answers remains open.

**Scoring note.** The inline thinking marker was identified during collection. All 60 original replies were subsequently rescored offline under the corrected rule without generating replacement answers. The per-question outcomes and summary are in `results/trial-02/rescored/`. Trial 01 is excluded because a missing Ollama runtime executable caused all 60 requests to fail before generation.
