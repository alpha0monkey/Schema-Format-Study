"""One ordered catalog supplies the DDL and all three prompt representations."""
import json

TABLES = {
    "students": {
        "description": "One row per student.",
        "columns": {
            "student_id": ("INTEGER PRIMARY KEY", "Student identifier."),
            "name": ("TEXT NOT NULL", "Student's full name."),
            "department_id": ("INTEGER NOT NULL REFERENCES departments(department_id)", "Student's home department."),
            "year": ("INTEGER NOT NULL CHECK (year BETWEEN 1 AND 4)", "Current year of study."),
        },
    },
    "departments": {
        "description": "One row per academic department.",
        "columns": {
            "department_id": ("INTEGER PRIMARY KEY", "Department identifier."),
            "department_name": ("TEXT NOT NULL UNIQUE", "Department name."),
        },
    },
    "courses": {
        "description": "One row per course.",
        "columns": {
            "course_id": ("INTEGER PRIMARY KEY", "Course identifier."),
            "course_name": ("TEXT NOT NULL UNIQUE", "Course title."),
            "department_id": ("INTEGER NOT NULL REFERENCES departments(department_id)", "Department offering the course."),
        },
    },
    "enrollments": {
        "description": "One row per student taking a course.",
        "columns": {
            "student_id": ("INTEGER NOT NULL REFERENCES students(student_id)", "Enrolled student."),
            "course_id": ("INTEGER NOT NULL REFERENCES courses(course_id)", "Course taken."),
            "grade": ("INTEGER CHECK (grade BETWEEN 0 AND 100)", "Numeric grade out of 100. NULL means ungraded."),
        },
        "constraint": "PRIMARY KEY (student_id, course_id)",
    },
}
FORMATS = ("markdown", "json", "yaml")


def representations():
    catalog, md, yaml = {}, [], []
    for name, table in TABLES.items():
        desc = table["description"]
        columns = {}
        catalog[name] = {"description": desc, "columns": columns}
        md.extend([f"## {name}", desc, "", "| Column | Definition | Description |",
                   "| --- | --- | --- |"])
        yaml.extend([f"{name}:", f"  description: {json.dumps(desc)}", "  columns:"])
        for column, (definition, meaning) in table["columns"].items():
            columns[column] = {"definition": definition, "description": meaning}
            md.append(f"| {column} | {definition} | {meaning} |")
            yaml.extend([f"    {column}:", f"      definition: {json.dumps(definition)}",
                         f"      description: {json.dumps(meaning)}"])
        if "constraint" in table:
            rule = table["constraint"]
            catalog[name]["constraint"] = rule
            md.extend(["", f"Constraint: {rule}"])
            yaml.append(f"  constraint: {json.dumps(rule)}")
        md.append("")
    return {"markdown": "\n".join(md).rstrip(), "json": json.dumps(catalog, indent=2),
            "yaml": "\n".join(yaml)}
