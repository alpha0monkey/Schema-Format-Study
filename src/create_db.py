"""Generate the fixed university fixture with no random or time-dependent inputs."""
import hashlib
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from schemas import TABLES

ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "data/university.sqlite3"
DEPARTMENTS = ["Computing", "Mathematics", "History", "Physics", "Music"]
COURSES = [
    ("Databases", 1), ("Algorithms", 1), ("Networks", 1), ("Algebra", 2),
    ("Statistics", 2), ("World History", 3), ("Archives", 3), ("Mechanics", 4),
    ("Optics", 4), ("Harmony", 5),
]
STUDENTS = [
    ("Ada Lin", 1, 1), ("Ben Park", 1, 2), ("Cora Shah", 1, 3), ("Dev Roy", 1, 4),
    ("Eli Chen", 1, 2), ("Faye Ali", 1, 3), ("Gia Rao", 2, 1), ("Hugo Bell", 2, 2),
    ("Iris Cole", 2, 3), ("Jay Cruz", 2, 4), ("Kai Reed", 2, 2), ("Lia West", 3, 1),
    ("Mia Tran", 3, 2), ("Noa Kim", 3, 3), ("Omar Khan", 4, 1), ("Pia Lane", 4, 2),
    ("Quin Hall", 4, 3), ("Rae Long", 4, 4), ("Sam King", 1, 1), ("Tia Moss", 3, 4),
]
# Ordered by student_id. Each pair is (course_id, grade).
LOADS = [
    [(1, 90), (2, 82), (5, 76)], [(1, 84), (3, 71)], [(1, 96), (2, 91), (4, 88)],
    [(2, 95), (3, 89), (8, 78)], [(1, None), (5, 82)], [(2, 78), (6, 90)],
    [(4, 81), (5, 89)], [(4, 74), (1, 86)], [(4, 98), (5, 96), (8, 93)],
    [(5, 92), (2, 84)], [(4, None)], [(6, 87), (7, 80)], [(6, 92), (1, 70)],
    [(6, 85), (7, 94)], [(8, 76), (9, 83)], [(8, 88), (5, 79)],
    [(9, 97), (8, 93), (4, 87)], [(8, 95), (9, None)], [], [],
]


def populate(db):
    db.execute("PRAGMA foreign_keys = ON")
    for name, table in TABLES.items():
        fields = [f"{col} {definition}" for col, (definition, _) in table["columns"].items()]
        if "constraint" in table:
            fields.append(table["constraint"])
        db.execute(f"CREATE TABLE {name} ({', '.join(fields)})")
    db.executemany("INSERT INTO departments VALUES (?, ?)", enumerate(DEPARTMENTS, 1))
    db.executemany("INSERT INTO courses VALUES (?, ?, ?)",
                   [(i, *row) for i, row in enumerate(COURSES, 1)])
    db.executemany("INSERT INTO students VALUES (?, ?, ?, ?)",
                   [(i, *row) for i, row in enumerate(STUDENTS, 1)])
    db.executemany("INSERT INTO enrollments VALUES (?, ?, ?)",
                   [(i, course, grade) for i, load in enumerate(LOADS, 1) for course, grade in load])
    db.commit()


def generate():
    DATABASE.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DATABASE.parent) as folder:
        path = Path(folder) / "university.sqlite3"
        with closing(sqlite3.connect(path)) as db:
            populate(db)
        try:
            os.link(path, DATABASE)
        except FileExistsError:
            if DATABASE.read_bytes() != path.read_bytes():
                raise SystemExit(f"Different database exists at {DATABASE}. Move it aside to regenerate.")
        print(f"{DATABASE}\nSHA-256 {hashlib.sha256(path.read_bytes()).hexdigest()}")


if __name__ == "__main__":
    generate()
