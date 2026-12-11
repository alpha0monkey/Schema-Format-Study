"""Question bank and independently specified expected rows in requested column order."""
import sqlite3
from contextlib import closing
from dataclasses import dataclass

from create_db import DATABASE


@dataclass(frozen=True)
class Question:
    id: str
    text: str
    sql: str
    expected: list[tuple]
    ordered: bool = False


QUESTIONS = [
    Question("Q01", "List the names of all fourth-year students.",
             "SELECT name FROM students WHERE year = 4",
             [("Dev Roy",), ("Jay Cruz",), ("Rae Long",), ("Tia Moss",)]),
    Question("Q02", "Which courses are offered by department 3? Return course ID and course name.",
             "SELECT course_id, course_name FROM courses WHERE department_id = 3",
             [(6, "World History"), (7, "Archives")]),
    Question("Q03", "How many students are in their second year?",
             "SELECT COUNT(*) FROM students WHERE year = 2", [(6,)]),
    Question("Q04", "For each year of study, return the year and number of students.",
             "SELECT year, COUNT(*) FROM students GROUP BY year", [(1, 5), (2, 6), (3, 5), (4, 4)]),
    Question("Q05", "Which enrollments are still ungraded? Return student ID and course ID.",
             "SELECT student_id, course_id FROM enrollments WHERE grade IS NULL", [(5, 1), (11, 4), (18, 9)]),
    Question("Q06", "What are the lowest and highest recorded grades, in that order?",
             "SELECT MIN(grade), MAX(grade) FROM enrollments", [(70, 98)]),
    Question("Q07", "Sort student names in reverse alphabetical order and return the first five names.",
             "SELECT name FROM students ORDER BY name DESC LIMIT 5",
             [("Tia Moss",), ("Sam King",), ("Rae Long",), ("Quin Hall",), ("Pia Lane",)], True),
    Question("Q08", "What is the average recorded grade for Databases, rounded to one decimal place?",
             """SELECT ROUND(AVG(e.grade), 1) FROM enrollments e JOIN courses c USING (course_id)
                WHERE c.course_name = 'Databases'""", [(85.2,)]),
    Question("Q09", "List the name and home department name of each third-year student.",
             """SELECT s.name, d.department_name FROM students s JOIN departments d USING (department_id)
                WHERE s.year = 3""",
             [("Cora Shah", "Computing"), ("Faye Ali", "Computing"), ("Iris Cole", "Mathematics"),
              ("Noa Kim", "History"), ("Quin Hall", "Physics")]),
    Question("Q10", "For every department, including those without students, return its name and student count.",
             """SELECT d.department_name, COUNT(s.student_id) FROM departments d
                LEFT JOIN students s USING (department_id) GROUP BY d.department_id""",
             [("Computing", 7), ("Mathematics", 5), ("History", 4), ("Physics", 4), ("Music", 0)]),
    Question("Q11", "Which course names have no enrollments?",
             """SELECT course_name FROM courses c WHERE NOT EXISTS
                (SELECT 1 FROM enrollments e WHERE e.course_id = c.course_id)""", [("Harmony",)]),
    Question("Q12", "Which students taking Databases have a different home department from the department offering that course? Return names.",
             """SELECT s.name FROM students s JOIN enrollments e USING (student_id)
                JOIN courses c USING (course_id)
                WHERE c.course_name = 'Databases' AND s.department_id <> c.department_id""",
             [("Hugo Bell",), ("Mia Tran",)]),
    Question("Q13", "Return the student ID and number of courses for students enrolled in at least three courses.",
             """SELECT student_id, COUNT(*) FROM enrollments GROUP BY student_id HAVING COUNT(*) >= 3""",
             [(1, 3), (3, 3), (4, 3), (9, 3), (17, 3)]),
    Question("Q14", "List the names of the students who are enrolled in no courses.",
             """SELECT name FROM students WHERE student_id NOT IN (SELECT student_id FROM enrollments)""",
             [("Sam King",), ("Tia Moss",)]),
    Question("Q15", "Return the three courses with the most enrollments. Show course ID and enrollment count, highest count first, breaking ties by lowest course ID.",
             """SELECT c.course_id, COUNT(e.student_id) AS n FROM courses c
                LEFT JOIN enrollments e USING (course_id) GROUP BY c.course_id
                ORDER BY n DESC, c.course_id LIMIT 3""", [(1, 6), (4, 6), (5, 6)], True),
    Question("Q16", "List course name and grade for each graded course taken by Iris Cole, lowest grade first, breaking ties by course name alphabetically.",
             """SELECT c.course_name, e.grade FROM students s JOIN enrollments e USING (student_id)
                JOIN courses c USING (course_id) WHERE s.name = 'Iris Cole' AND e.grade IS NOT NULL
                ORDER BY e.grade, c.course_name""", [("Mechanics", 93), ("Statistics", 96), ("Algebra", 98)], True),
    Question("Q17", "How many distinct students take at least one course offered by Physics?",
             """SELECT COUNT(DISTINCT e.student_id) FROM enrollments e JOIN courses c USING (course_id)
                JOIN departments d ON c.department_id = d.department_id WHERE d.department_name = 'Physics'""", [(6,)]),
    Question("Q18", "Which students earned more than the Databases course average in Databases? Return their names.",
             """SELECT s.name FROM students s JOIN enrollments e USING (student_id)
                JOIN courses c USING (course_id) WHERE c.course_name = 'Databases'
                AND e.grade > (SELECT AVG(x.grade) FROM enrollments x WHERE x.course_id = c.course_id)""",
             [("Ada Lin",), ("Cora Shah",), ("Hugo Bell",)]),
    Question("Q19", "Which home department names are represented among students taking both Algebra and Mechanics?",
             """SELECT DISTINCT d.department_name FROM departments d JOIN students s USING (department_id)
                WHERE s.student_id IN (SELECT student_id FROM enrollments JOIN courses USING (course_id)
                WHERE course_name IN ('Algebra', 'Mechanics') GROUP BY student_id HAVING COUNT(*) = 2)""",
             [("Mathematics",), ("Physics",)]),
    Question("Q20", "For every department, return its name and the highest recorded grade in any course it offers. Include departments without a recorded grade, with NULL as the grade. Sort alphabetically by department name.",
             """SELECT d.department_name, MAX(e.grade) FROM departments d LEFT JOIN courses c USING (department_id)
                LEFT JOIN enrollments e USING (course_id) GROUP BY d.department_id ORDER BY d.department_name""",
             [("Computing", 96), ("History", 94), ("Mathematics", 98), ("Music", None), ("Physics", 97)], True),
]


def matches(question, rows, width):
    if width != len(question.expected[0]):
        return False
    if question.ordered:
        return rows == question.expected
    return set(rows) == set(question.expected)


def validate(path=DATABASE):
    if len(QUESTIONS) != 20 or len({q.id for q in QUESTIONS}) != 20:
        raise ValueError("Expected 20 unique questions")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or db.execute("PRAGMA foreign_key_check").fetchall():
            raise ValueError("Database integrity check failed")
        for question in QUESTIONS:
            cursor = db.execute(question.sql)
            rows = cursor.fetchall()
            if not matches(question, rows, len(cursor.description)):
                raise ValueError(f"{question.id}: expected {question.expected!r}, got {rows!r}")
    return len(QUESTIONS)


if __name__ == "__main__":
    print(f"Validated {validate()} reference queries against their answer keys.")
