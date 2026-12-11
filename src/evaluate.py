"""Bounded evaluation of a single untrusted SELECT on a fresh in-memory backup."""
import base64
import math
import re
import sqlite3
import time
from contextlib import closing

from questions import matches
from schemas import TABLES

SECONDS = 2.0
ROW_LIMIT = 2000
# Operate only on university data, using pure SQL functions relevant to this study.
FUNCTIONS = set("""
    abs avg cast ceil ceiling char coalesce concat concat_ws count dense_rank first_value floor
    glob group_concat hex if ifnull iif instr lag last_value lead length like likelihood likely
    lower ltrim max min nth_value ntile nullif percent_rank printf rank replace round row_number
    rtrim sign substr substring sum total trim typeof unicode unlikely upper
""".split())
FENCE = re.compile(r"```(?:sql|sqlite)?[ \t]*\r?\n(.*?)\r?\n```", re.I | re.S)
# Skip quoted values, quoted identifiers and comments when finding statement boundaries.
TOKENS = re.compile(r"""--[^\n]*|/\*[\s\S]*?(?:\*/|$)|'(?:''|[^'])*'|"(?:""|[^"])*"|`(?:``|[^`])*`|\[[^\]]*\]|[A-Za-z_][\w$]*|[^\s]""")


class Rejected(ValueError):
    def __init__(self, category, detail):
        self.category = category
        super().__init__(detail)


def extract(raw):
    sql = raw.strip()
    # Some Qwen replies omit the opening tag. Accept that case only for a
    # recognizable prose intro, never by searching arbitrary text for SELECT.
    tagged = sql.startswith("<think>") and sql.count("<think>") == 1
    prose = re.match(r"^(?:okay|alright|let|we|i|the|first|so)\b", sql, re.I)
    if tagged or (prose and "<think>" not in sql):
        boundary = re.search(r"(?m)^[ \t]*</think>[ \t]*\r?$", sql)
        if not boundary or sql.count("</think>") != 1:
            raise Rejected("response format error", "Prose without an unambiguous final-answer boundary")
        sql = sql[boundary.end():].strip()
    if not sql:
        raise Rejected("empty response", "No answer text")
    fenced = FENCE.fullmatch(sql)
    if fenced:
        sql = fenced[1].strip()
    if len(sql) > 16000:
        raise Rejected("resource limit", "SQL text exceeds 16000 characters")
    tokens = [t for t in TOKENS.findall(sql) if not t.startswith(("--", "/*"))]
    if tokens and tokens[-1] == ";":
        tokens.pop()
    if ";" in tokens:
        raise Rejected("unsafe query", "Multiple statements or extra terminators")
    first = tokens[0].upper() if tokens else ""
    if first == "WITH":
        depth = 0
        for token in tokens[1:]:
            if token == "(":
                depth += 1
            elif token == ")":
                depth -= 1
            elif depth == 0 and token.upper() in {"SELECT", "DELETE", "UPDATE", "INSERT", "REPLACE", "VALUES"}:
                first = token.upper()
                break
    if first != "SELECT":
        raise Rejected("unsafe query", "Expected one SELECT, optionally introduced by WITH")
    return sql


def authorize(action, arg1, arg2, database, source):
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ and arg1 in TABLES and database in ("main", None):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION and arg2.lower() in FUNCTIONS:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def json_cell(value):
    if isinstance(value, bytes):
        return {"blob_base64": base64.b64encode(value).decode("ascii")}
    if isinstance(value, float) and not math.isfinite(value):
        return {"real": str(value)}
    return value


def evaluate(raw, question, database):
    result = {"sql": None, "executed": False, "matched": False, "rows": None, "columns": None,
              "category": None, "detail": None}
    try:
        sql = extract(raw)
        result["sql"] = sql
        with closing(sqlite3.connect(":memory:")) as db:
            with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as src:
                src.backup(db)
            db.execute("PRAGMA query_only = ON")
            db.execute("PRAGMA trusted_schema = OFF")
            db.execute("PRAGMA temp_store = MEMORY")
            db.execute("PRAGMA hard_heap_limit = 67108864")
            if hasattr(sqlite3, "SQLITE_DBCONFIG_DQS_DML"):
                db.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, False)
            for limit, value in [(sqlite3.SQLITE_LIMIT_LENGTH, 65536), (sqlite3.SQLITE_LIMIT_COLUMN, 64),
                                 (sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 64), (sqlite3.SQLITE_LIMIT_COMPOUND_SELECT, 32),
                                 (sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 0), (sqlite3.SQLITE_LIMIT_ATTACHED, 0)]:
                db.setlimit(limit, value)
            deadline = time.monotonic() + SECONDS
            db.set_progress_handler(lambda: time.monotonic() >= deadline, 500)
            db.set_authorizer(authorize)
            cursor = db.execute(sql)
            columns = [c[0] for c in cursor.description]
            rows = []
            size = 0
            for row in cursor:
                size += sum(len(v) if isinstance(v, (str, bytes)) else 8 for v in row)
                if len(rows) >= ROW_LIMIT or size > 1_000_000:
                    raise Rejected("resource limit", "Result exceeds row or size limit")
                rows.append(row)
        correct = matches(question, rows, len(columns))
        result.update(executed=True, matched=correct, category="match" if correct else "other/needs review",
                      columns=columns, rows=[[json_cell(v) for v in row] for row in rows])
    except MemoryError:
        result.update(category="resource limit", detail="SQLite memory budget exceeded")
    except Rejected as exc:
        result.update(category=exc.category, detail=str(exc))
    except (sqlite3.Error, ValueError, OverflowError) as exc:
        message = str(exc)
        code = getattr(exc, "sqlite_errorcode", None)
        category = "other/needs review"
        if code == sqlite3.SQLITE_INTERRUPT:
            category = "timeout"
        elif code == sqlite3.SQLITE_AUTH or "not authorized" in message:
            category = "unsafe query"
        elif message.startswith("no such table:"):
            category = "wrong table"
        elif message.startswith("no such column:"):
            category = "wrong column"
        elif any(term in message for term in ("syntax error", "incomplete input", "unrecognized token")):
            category = "syntax error"
        result.update(category=category, detail=message)
    return result
