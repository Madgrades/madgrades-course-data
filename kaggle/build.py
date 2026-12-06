"""Builds the Kaggle dataset from tables/: one CSV per table, a SQLite database, and its metadata.

Usage: python3 kaggle/build.py OUTPUT_DIR

Uses only the standard library, so it runs anywhere Python 3.9+ does.
"""

import csv
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TABLES = ROOT / "tables"

GRADES = ["a", "ab", "b", "bc", "c", "d", "f", "s", "u", "cr", "n", "p", "i", "nw", "nr", "other"]
GRADE_NAMES = {
    "a": "A",
    "ab": "AB",
    "b": "B",
    "bc": "BC",
    "c": "C",
    "d": "D",
    "f": "F",
    "s": "S (satisfactory)",
    "u": "U (unsatisfactory)",
    "cr": "CR (credit)",
    "n": "N (no credit)",
    "p": "P (progress)",
    "i": "I (incomplete)",
    "nw": "NW (no work)",
    "nr": "NR (not reported)",
    "other": "other",
}

SECTION_KEY = {
    "term_code": "Term, e.g. 1272 for Fall 2026: 1 + the last two digits of the academic year's end, then 2 for fall, 4 for spring, 6 for summer.",
    "subject_code": "Numeric subject code, e.g. 266 for Computer Sciences. See subjects.",
    "course_number": "Course number within the subject, e.g. 300.",
    "offer": "Offering number. From 1204 on, it numbers the listings of a cross-listed course.",
    "session": "Session code, e.g. A1 for the regular semester.",
    "component": "Section type, e.g. LEC, DIS, LAB, SEM.",
    "section": "Section number, e.g. 001.",
}

# Every table: its description, and each column's description. Columns not listed are text.
TABLES_DOC = {
    "subjects": (
        "One row per subject, with its current names.",
        {
            "subject_code": SECTION_KEY["subject_code"],
            "abbreviation": "Subject abbreviation, e.g. COMP SCI.",
            "name": "Full subject name, from the DIRs.",
            "short_description": "Subject name as the grade reports print it, often truncated.",
        },
    ),
    "instructors": (
        "One row per instructor, with their current name.",
        {
            "instructor_id": "Instructor's employee ID.",
            "name": "Instructor's name.",
        },
    ),
    "offerings": (
        "One row per course offered under a subject and number in a term, with its title and cross-listing.",
        {
            "term_code": SECTION_KEY["term_code"],
            "subject_code": SECTION_KEY["subject_code"],
            "course_number": SECTION_KEY["course_number"],
            "offer": "Offering number; blank when the term has no DIR. From 1204 on, it numbers the listings of a cross-listed course.",
            "title": "Course title that term, from the grade report; blank if the term has no grade report yet.",
            "cross_listing": "The cross-listed course this listing belongs to, named by its primary listing as subject_code-course_number. Listings with the same value are one course that term.",
            "cross_listing_basis": "How cross_listing was decided: offer_numbers (confirmed by offering numbers, 1204 on), shared_sections (inferred from identical sections), or blank (unknown, no DIR).",
        },
    ),
    "sections": (
        "One row per section, from the Departmental Instructional Reports (DIRs, summer 2006 on).",
        {
            **SECTION_KEY,
            "academic_group_code": "School or college, e.g. L&S.",
            "combined_enrollment": "Enrollment across all sections combined with this one (cross-listed or meeting together); the same total repeats on each.",
            "total_enrollment": "Enrollment in this section.",
        },
    ),
    "meetings": (
        "One row per time and place a section meets. Joins to sections on its first seven columns.",
        {
            **SECTION_KEY,
            "start_time": "Start time, HH:MM, 24-hour.",
            "end_time": "End time, HH:MM, 24-hour.",
            **{d: f"1 if the section meets on {n}." for d, n in [("mon", "Monday"), ("tue", "Tuesday"), ("wed", "Wednesday"), ("thu", "Thursday"), ("fri", "Friday"), ("sat", "Saturday"), ("sun", "Sunday")]},
            "facility": "Building and room codes, e.g. 0114 0184, or ONLINE.",
        },
    ),
    "teachings": (
        "One row per instructor of a section. Joins to sections on its first seven columns, and to instructors on instructor_id.",
        {
            **SECTION_KEY,
            "instructor_id": "Instructor's employee ID. See instructors.",
            "instructor_role": "Role from 1204 on, e.g. P for primary instructor.",
        },
    ),
    "grades": (
        "One row per grade distribution in a grade report (1996 on). Joins to sections, where the term has a DIR, on term_code, subject_code, course_number and section.",
        {
            "term_code": SECTION_KEY["term_code"],
            "subject_code": SECTION_KEY["subject_code"],
            "course_number": SECTION_KEY["course_number"],
            "section": SECTION_KEY["section"],
            "section_extra": "Rest of a combined section number (1032 only).",
            "occurrence": "1, or 2 and up for a section the report prints more than once.",
            "academic_group_code": "School or college, e.g. L&S.",
            "num_grades": "Number of grades given.",
            "redacted": "1 if the registrar redacted the section (5 or fewer grades): its GPA and grades are blank, meaning unknown.",
            "ave_gpa": "Average GPA; blank when redacted or when only non-GPA grades were given.",
            **{
                f"{g}_{kind}": (
                    f"Percent of grades that were {GRADE_NAMES[g]}, as printed."
                    if kind == "pct"
                    else f"Number of {GRADE_NAMES[g]} grades, derived from the percent."
                )
                for g in GRADES
                for kind in ("pct", "count")
            },
        },
    ),
}

INTEGER = {"term_code", "offer", "occurrence", "num_grades", "combined_enrollment", "total_enrollment"} | {
    f"{g}_count" for g in GRADES
}
REAL = {"ave_gpa"} | {f"{g}_pct" for g in GRADES}
BOOLEAN = {"redacted", "mon", "tue", "wed", "thu", "fri", "sat", "sun"}

# Columns worth an index for joins and lookups, per table.
INDEXES = {
    "offerings": [["term_code", "subject_code", "course_number"], ["cross_listing"]],
    "sections": [list(SECTION_KEY)],
    "meetings": [list(SECTION_KEY)],
    "teachings": [list(SECTION_KEY), ["instructor_id"]],
    "grades": [["term_code", "subject_code", "course_number", "section"]],
}


def column_type(column):
    if column in INTEGER or column in BOOLEAN:
        return "INTEGER"
    if column in REAL:
        return "REAL"
    return "TEXT"


def kaggle_type(column):
    """A column's type in Kaggle's metadata."""
    if column in BOOLEAN:
        return "boolean"
    return {"INTEGER": "integer", "REAL": "decimal"}.get(column_type(column), "string")


def convert(column, value):
    """A CSV value as SQLite stores it: blank is NULL, booleans are 0 or 1."""
    if value == "":
        return None
    if column in BOOLEAN:
        return {"true": 1, "false": 0}[value]
    if column in INTEGER:
        return int(value)
    if column in REAL:
        return float(value)
    return value


def table_files(name):
    """A table's CSVs: the one file, or each term's file in term order."""
    single = TABLES / f"{name}.csv"
    if single.exists():
        return [single]
    return sorted((TABLES / name).glob("*.csv"), key=lambda p: int(p.stem))


def build(output):
    output.mkdir(parents=True, exist_ok=True)
    database = output / "madgrades.sqlite"
    database.unlink(missing_ok=True)
    db = sqlite3.connect(database)
    resources = []
    for name, (description, docs) in TABLES_DOC.items():
        files = table_files(name)
        with files[0].open(newline="") as f:
            columns = next(csv.reader(f))
        missing = set(columns) ^ set(docs)
        if missing:
            sys.exit(f"{name}: columns and descriptions differ: {sorted(missing)}")

        db.execute(f"CREATE TABLE {name} ({', '.join(f'{c} {column_type(c)}' for c in columns)})")
        insert = f"INSERT INTO {name} VALUES ({', '.join('?' for _ in columns)})"
        with (output / f"{name}.csv").open("w", newline="") as out:
            writer = csv.writer(out, lineterminator="\n")
            writer.writerow(columns)
            for file in files:
                with file.open(newline="") as f:
                    rows = list(csv.reader(f))[1:]
                writer.writerows(rows)
                db.executemany(insert, ([convert(c, v) for c, v in zip(columns, row)] for row in rows))
        for i, index in enumerate(INDEXES.get(name, [])):
            db.execute(f"CREATE INDEX {name}_{i} ON {name} ({', '.join(index)})")

        resources.append(
            {
                "path": f"{name}.csv",
                "description": description,
                "schema": {
                    "fields": [
                        {
                            "name": c,
                            "description": docs[c],
                            "type": kaggle_type(c),
                        }
                        for c in columns
                    ]
                },
            }
        )
    db.commit()
    db.execute("VACUUM")
    db.close()

    resources.append(
        {
            "path": "madgrades.sqlite",
            "description": "Every table above in one SQLite database, with typed columns and indexes for joins.",
        }
    )
    metadata = json.loads((ROOT / "kaggle" / "dataset-metadata.json").read_text())
    metadata["description"] = (ROOT / "kaggle" / "description.md").read_text()
    metadata["resources"] = resources
    (output / "dataset-metadata.json").write_text(json.dumps(metadata, indent=2) + "\n")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    build(Path(sys.argv[1]))
