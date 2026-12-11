"""Summarize one trial and align outcomes by question ID, including partial trials."""
import argparse
import csv
import hashlib
import json
import shutil
import subprocess
from collections import Counter
from pathlib import Path

from evaluate import evaluate
from questions import Question
from schemas import FORMATS


def percent(n, denominator):
    return 100 * n / denominator if denominator else None


def summarize(folder, rescore=False):
    manifest = json.loads((folder / "manifest.json").read_text())
    ids = manifest["question_ids"]
    formats = manifest["formats"]
    if formats != list(FORMATS) or len(set(ids)) != len(ids):
        raise ValueError("Unexpected trial design in manifest")
    output = folder
    if rescore:
        database = (folder / "university.sqlite3").resolve()
        if hashlib.sha256(database.read_bytes()).hexdigest() != manifest["database_sha256"]:
            raise ValueError("Trial database differs from the recorded snapshot")
        output = folder / "rescored"
        output.mkdir(exist_ok=True)
    records = {}
    incomplete_tail = False
    with (folder / "runs.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            if not line.endswith("\n"):
                incomplete_tail = True
                break
            row = json.loads(line)
            key = row["question_id"], row["format"]
            if key in records or key[0] not in ids or key[1] not in formats:
                raise ValueError(f"Unexpected or duplicate observation {key}")
            if rescore and row["generated"]:
                expected = [tuple(values) for values in row["expected_rows"]]
                question = Question(key[0], "", row["reference_sql"], expected, row["ordered"])
                row.update(evaluate(row["raw_response"]["response"], question, database))
            records[key] = row
    summary = {"incomplete_final_record": incomplete_tail, "questions": len(ids), "questions_attempted": len({q for q, _ in records}),
               "complete_triplets": sum(all((q, f) in records for f in formats) for q in ids),
               "planned_runs": len(ids) * len(formats), "attempted_runs": len(records), "by_format": {}}
    for fmt in formats:
        rows = [r for (_, f), r in records.items() if f == fmt]
        generated = sum(r["generated"] for r in rows)
        executed = sum(r["executed"] for r in rows)
        matched = sum(r["matched"] for r in rows)
        summary["by_format"][fmt] = {
            "attempted": len(rows), "missing": len(ids) - len(rows), "generated": generated,
            "executed": executed, "matched": matched, "execution_accuracy_pct": percent(matched, len(rows)),
            "valid_sql_pct": percent(executed, generated), "executed_per_attempt_pct": percent(executed, len(rows)),
            "error_counts": dict(Counter(r["category"] for r in rows if not r["matched"])),
        }
    if rescore:
        summary["evaluator_sha256"] = hashlib.sha256(Path(__file__).with_name("evaluate.py").read_bytes()).hexdigest()
        with (output / "scores.jsonl").open("w", encoding="utf-8") as stream:
            fields = ("question_id", "format", "sql", "executed", "matched", "category", "detail", "rows", "columns")
            for row in records.values():
                stream.write(json.dumps({field: row[field] for field in fields}) + "\n")
    with (output / "paired.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["question_id", *formats])
        for q in ids:
            writer.writerow([q, *[records.get((q, f), {}).get("category", "not run") for f in formats]])
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def plot(folder, summary):
    if not summary["attempted_runs"]:
        raise ValueError("A plot needs at least one recorded attempt")
    gnuplot = shutil.which("gnuplot")
    if not gnuplot:
        raise ValueError("The optional plot requires gnuplot on PATH")
    lines = []
    for fmt, counts in summary["by_format"].items():
        values = [counts["execution_accuracy_pct"], counts["valid_sql_pct"]]
        lines.append(" ".join([fmt, *(str(x) if x is not None else "NaN" for x in values)]))
    # Fixed script and filename. Only computed numbers and the three known format names enter the data.
    script = """
set terminal svg size 800,460 font 'sans,13'
set output 'comparison.svg'
set title 'SQL results by schema format'
set ylabel 'Percent'
set yrange [0:105]
set ytics 20
set grid ytics
set key outside bottom center horizontal
set style data histograms
set style histogram clustered gap 1
set style fill solid 0.9 noborder
set boxwidth 0.8
$data << EOD
""" + "\n".join(lines) + """
EOD
plot $data using 2:xtic(1) title 'Execution accuracy' lc rgb '#31688e', \
     $data using 3 title 'Valid SQL rate' lc rgb '#279778'
"""
    subprocess.run([gnuplot, "-d"], input=script, text=True, cwd=folder, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("--plot", action="store_true")
    parser.add_argument("--rescore", action="store_true", help="evaluate saved replies offline into the rescored subdirectory")
    args = parser.parse_args()
    try:
        report = summarize(args.trial, rescore=args.rescore)
        print(json.dumps(report, indent=2))
        if args.plot:
            plot(args.trial / "rescored" if args.rescore else args.trial, report)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Analysis failed: {exc}\n")
