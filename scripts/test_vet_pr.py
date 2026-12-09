#!/usr/bin/env python3
"""Unit tests for scripts/vet_pr.py."""

from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vet_pr  # noqa: E402

GRADES_HEADER = [
    "source",
    "academic_group_code",
    "subject_code",
    "subject_abbreviation",
    "subject_short_description",
    "course_number",
    "course_name",
    "section",
    "section_extra",
    "num_grades",
    "redacted",
    "ave_gpa",
] + [
    col
    for gt in vet_pr.GRADE_TYPES
    for col in (f"{gt}_pct", f"{gt}_count")
]

DIR_HEADER = [
    "source",
    "academic_group_code",
    "subject_code",
    "subject_name",
    "session",
    "course_number",
    "component",
    "section",
    "offer",
    "start_time",
    "end_time",
    "facility",
    "combined_enrollment",
    "total_enrollment",
    "instructor_id",
    "instructor_role",
    "instructor_name",
]


def make_grade_row(
    *,
    subj: str = "240",
    cnum: str = "101",
    cname: str = "Intro Engineering",
    sect: str = "001",
    acad: str = "EGR",
    num_grades: int = 20,
    redacted: bool = False,
    ave_gpa: str = "4.000",
    a_pct: str = "100.0",
    a_count: str = "20",
    other_pct: str = "0",
) -> dict[str, str]:
    row = {h: "" for h in GRADES_HEADER}
    row.update(
        {
            "source": "p1:r1",
            "academic_group_code": acad,
            "subject_code": subj,
            "subject_abbreviation": "ENGR",
            "subject_short_description": "ENGINEERING",
            "course_number": cnum,
            "course_name": cname,
            "section": sect,
            "section_extra": "",
            "num_grades": str(num_grades),
            "redacted": "true" if redacted else "false",
            "ave_gpa": "" if redacted else ave_gpa,
        }
    )
    for gt in vet_pr.GRADE_TYPES:
        if redacted:
            row[f"{gt}_pct"] = "0" if gt in ("cr", "n", "p", "i", "nw", "nr", "other") else ""
            row[f"{gt}_count"] = "0" if gt in ("cr", "n", "p", "i", "nw", "nr", "other") else ""
        else:
            row[f"{gt}_pct"] = "0"
            row[f"{gt}_count"] = "0"
    if not redacted:
        row["a_pct"] = a_pct
        row["a_count"] = a_count
        row["other_pct"] = other_pct
    return row


def make_dir_row(
    *,
    subj: str = "240",
    cnum: str = "101",
    sect: str = "001",
    iid: str = "0001234567",
    iname: str = "JANE DOE",
) -> dict[str, str]:
    return {
        "source": "p1:r1",
        "academic_group_code": "EGR",
        "subject_code": subj,
        "subject_name": "ENGINEERING",
        "session": "A1",
        "course_number": cnum,
        "component": "LEC",
        "section": sect,
        "offer": "1",
        "start_time": "09:55",
        "end_time": "10:45",
        "facility": "ENGR 100",
        "combined_enrollment": "",
        "total_enrollment": "20",
        "instructor_id": iid,
        "instructor_role": "PI",
        "instructor_name": iname,
    }


def write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def populate_valid_repo(root: Path, term: int = 1214) -> list[str]:
    """Create a minimal valid repository with a prior term (1204) and new term."""
    prev_term = term - 10
    for t in (prev_term, term):
        grades = [
            make_grade_row(cnum="101", cname="Intro Engineering", sect="001"),
            make_grade_row(cnum="202", cname="Statics", sect="001"),
            make_grade_row(cnum="299", cname="Independent Study", sect="001", num_grades=3, redacted=True),
        ]
        dirs = [
            make_dir_row(cnum="101", sect="001"),
            make_dir_row(cnum="202", sect="001"),
            make_dir_row(cnum="299", sect="001"),
        ]
        write_csv(root / "raw" / f"{t}-PDGR.csv", GRADES_HEADER, grades)
        write_csv(root / "clean" / "grades" / f"{t}.csv", GRADES_HEADER, grades)
        write_csv(root / "raw" / f"{t}-DIR.csv", DIR_HEADER, dirs)
        write_csv(root / "clean" / "dir" / f"{t}.csv", DIR_HEADER, dirs)
        write_csv(
            root / "tables" / "grades" / f"{t}.csv",
            ["term_code", "subject_code", "course_number", "section"],
            [
                {"term_code": str(t), "subject_code": "240", "course_number": c, "section": "001"}
                for c in ("101", "202", "299")
            ],
        )
        write_csv(
            root / "tables" / "sections" / f"{t}.csv",
            ["term_code", "subject_code", "course_number", "section"],
            [
                {"term_code": str(t), "subject_code": "240", "course_number": c, "section": "001"}
                for c in ("101", "202", "299")
            ],
        )

    write_csv(
        root / "tables" / "subjects.csv",
        ["subject_code", "abbreviation", "name", "short_description"],
        [{"subject_code": "240", "abbreviation": "ENGR", "name": "ENGINEERING", "short_description": "ENGINEERING"}],
    )
    write_csv(
        root / "tables" / "instructors.csv",
        ["instructor_id", "name"],
        [{"instructor_id": "0001234567", "name": "JANE DOE"}],
    )
    (root / "pdf-archive.rev").write_text("a" * 40 + "\n", encoding="utf-8")

    return [
        "pdf-archive.rev",
        f"raw/{term}-PDGR.csv",
        f"raw/{term}-DIR.csv",
        f"clean/grades/{term}.csv",
        f"clean/dir/{term}.csv",
        f"tables/grades/{term}.csv",
        f"tables/sections/{term}.csv",
        "tables/instructors.csv",
    ]


class TestNarrowScope(unittest.TestCase):
    def test_data_only_paths_allowed(self) -> None:
        ok, non_data = vet_pr.check_narrow_scope(
            [
                "raw/1214-PDGR.csv",
                "clean/grades/1214.csv",
                "tables/instructors.csv",
                "kaggle/grades.csv",
                "pdf-archive.rev",
            ]
        )
        self.assertTrue(ok)
        self.assertEqual(non_data, [])

    def test_non_data_paths_disqualify_auto_merge(self) -> None:
        ok, non_data = vet_pr.check_narrow_scope(
            [
                "raw/1214-PDGR.csv",
                ".github/workflows/vet-pr.yml",
                "scripts/vet_pr.py",
                "compose.yaml",
            ]
        )
        self.assertFalse(ok)
        self.assertEqual(
            non_data,
            [".github/workflows/vet-pr.yml", "scripts/vet_pr.py", "compose.yaml"],
        )

    def test_empty_changes_disqualify_auto_merge(self) -> None:
        ok, non_data = vet_pr.check_narrow_scope([])
        self.assertFalse(ok)
        self.assertEqual(non_data, [])


class TestVettingGates(unittest.TestCase):
    def test_valid_term_passes_all_gates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root)
            report = vet_pr.vet_repository(root, changed)
            self.assertTrue(report.narrow_scope_ok)
            self.assertTrue(report.all_gates_passed)
            self.assertTrue(report.auto_merge_eligible)
            self.assertEqual(report.changed_terms, (1214,))
            self.assertEqual(report.total_grades_in_changed_terms, 43)
            md = vet_pr.render_markdown(report)
            self.assertIn("Course Data Vetting Scorecard: PASS", md)
            self.assertIn("`eligible`", md)

    def test_non_data_file_sets_auto_merge_false_even_if_gates_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root) + ["compose.yaml"]
            report = vet_pr.vet_repository(root, changed)
            self.assertTrue(report.all_gates_passed)
            self.assertFalse(report.narrow_scope_ok)
            self.assertFalse(report.auto_merge_eligible)

    def test_column_mismatch_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root)
            with (root / "raw" / "1214-PDGR.csv").open("a", encoding="utf-8") as f:
                f.write("bad,row\n")
            report = vet_pr.vet_repository(root, changed)
            self.assertFalse(report.all_gates_passed)
            gate = {g.name: g for g in report.gates}["Column count consistency"]
            self.assertFalse(gate.passed)

    def test_raw_to_clean_row_drop_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root)
            rows = [make_grade_row(cnum="101", cname="Intro Engineering")]
            write_csv(root / "clean" / "grades" / "1214.csv", GRADES_HEADER, rows)
            report = vet_pr.vet_repository(root, changed)
            self.assertFalse(report.all_gates_passed)
            gate = {g.name: g for g in report.gates}["Raw-to-clean row parity"]
            self.assertFalse(gate.passed)

    def test_unredacted_pct_sum_gt_100_5_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root)
            rows = [
                make_grade_row(cnum="101", a_pct="100.0", other_pct="1.0"),
                make_grade_row(cnum="202", cname="Statics"),
                make_grade_row(cnum="299", cname="Independent Study", num_grades=3, redacted=True),
            ]
            write_csv(root / "clean" / "grades" / "1214.csv", GRADES_HEADER, rows)
            report = vet_pr.vet_repository(root, changed)
            self.assertFalse(report.all_gates_passed)
            gate = {g.name: g for g in report.gates}["Unredacted pct_sum <= 100.5%"]
            self.assertFalse(gate.passed)

    def test_redacted_nonzero_pct_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root)
            bad_redacted = make_grade_row(cnum="299", cname="Independent Study", num_grades=3, redacted=True)
            bad_redacted["cr_pct"] = "50.0"
            rows = [
                make_grade_row(cnum="101"),
                make_grade_row(cnum="202", cname="Statics"),
                bad_redacted,
            ]
            write_csv(root / "clean" / "grades" / "1214.csv", GRADES_HEADER, rows)
            report = vet_pr.vet_repository(root, changed)
            self.assertFalse(report.all_gates_passed)
            gate = {g.name: g for g in report.gates}["Redacted rows have zero pcts"]
            self.assertFalse(gate.passed)

    def test_leaked_footnote_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root)
            rows = [
                make_grade_row(cnum="101", cname="Please note starting in Spring 2020"),
                make_grade_row(cnum="202", cname="Statics"),
                make_grade_row(cnum="299", cname="Independent Study", num_grades=3, redacted=True),
            ]
            write_csv(root / "clean" / "grades" / "1214.csv", GRADES_HEADER, rows)
            report = vet_pr.vet_repository(root, changed)
            self.assertFalse(report.all_gates_passed)
            gate = {g.name: g for g in report.gates}["No leaked footnotes, headers, or bad glyphs"]
            self.assertFalse(gate.passed)

    def test_nonlaw_gpa_delta_rate_fails_above_1pct(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root)
            rows = [
                make_grade_row(cnum="101", ave_gpa="2.500", a_pct="100.0"),
                make_grade_row(cnum="202", cname="Statics"),
                make_grade_row(cnum="299", cname="Independent Study", num_grades=3, redacted=True),
            ]
            write_csv(root / "clean" / "grades" / "1214.csv", GRADES_HEADER, rows)
            report = vet_pr.vet_repository(root, changed)
            self.assertFalse(report.all_gates_passed)
            gate = {g.name: g for g in report.gates}["Non-LAW GPA delta rate <= 1.0%"]
            self.assertFalse(gate.passed)

    def test_term_1032_excluded_from_gpa_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root, term=1032)
            rows = [
                make_grade_row(cnum="101", ave_gpa="2.500", a_pct="100.0"),
                make_grade_row(cnum="202", cname="Statics"),
                make_grade_row(cnum="299", cname="Independent Study", num_grades=3, redacted=True),
            ]
            write_csv(root / "clean" / "grades" / "1032.csv", GRADES_HEADER, rows)
            report = vet_pr.vet_repository(root, changed)
            gate = {g.name: g for g in report.gates}["Non-LAW GPA delta rate <= 1.0%"]
            self.assertTrue(gate.passed)

    def test_join_rate_below_96_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root)
            write_csv(
                root / "tables" / "sections" / "1214.csv",
                ["term_code", "subject_code", "course_number", "section"],
                [{"term_code": "1214", "subject_code": "240", "course_number": "101", "section": "001"}],
            )
            report = vet_pr.vet_repository(root, changed)
            self.assertFalse(report.all_gates_passed)
            gate = {g.name: g for g in report.gates}["Grades-to-sections join rate >= 96.0%"]
            self.assertFalse(gate.passed)

    def test_cascade_up_title_bleed_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root)
            # In 1204, 240-101 was "Intro Engineering". In 1214, it gets "Statics"
            # matching the next course 240-202.
            rows = [
                make_grade_row(cnum="101", cname="Statics"),
                make_grade_row(cnum="202", cname="Statics"),
                make_grade_row(cnum="299", cname="Independent Study", num_grades=3, redacted=True),
            ]
            write_csv(root / "clean" / "grades" / "1214.csv", GRADES_HEADER, rows)
            report = vet_pr.vet_repository(root, changed)
            self.assertFalse(report.all_gates_passed)
            gate = {g.name: g for g in report.gates}["No cascadeUp title bleed"]
            self.assertFalse(gate.passed)

    def test_blank_instructor_name_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root)
            write_csv(
                root / "tables" / "instructors.csv",
                ["instructor_id", "name"],
                [
                    {"instructor_id": "0001234567", "name": "JANE DOE"},
                    {"instructor_id": "0009999999", "name": ""},
                ],
            )
            report = vet_pr.vet_repository(root, changed)
            self.assertFalse(report.all_gates_passed)
            gate = {g.name: g for g in report.gates}["No blank instructor names"]
            self.assertFalse(gate.passed)

    def test_row_drop_over_15pct_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root)
            # Previous term 1204 had 3 rows; drop 1214 to 1 row (-66.7%).
            rows = [make_grade_row(cnum="101")]
            write_csv(root / "raw" / "1214-PDGR.csv", GRADES_HEADER, rows)
            write_csv(root / "clean" / "grades" / "1214.csv", GRADES_HEADER, rows)
            report = vet_pr.vet_repository(root, changed)
            self.assertFalse(report.all_gates_passed)
            gate = {g.name: g for g in report.gates}["No >15% row drop vs prior same-season term"]
            self.assertFalse(gate.passed)

    def test_cli_json_and_markdown_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root)
            md_out = root / "out" / "scorecard.md"
            json_out = root / "out" / "summary.json"
            rc = vet_pr.main(
                [
                    "--repo",
                    str(root),
                    "--changed-files",
                    ",".join(changed),
                    "--markdown-out",
                    str(md_out),
                    "--json-out",
                    str(json_out),
                ]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(md_out.is_file())
            data = json.loads(json_out.read_text(encoding="utf-8"))
            self.assertTrue(data["auto_merge_eligible"])
            self.assertTrue(data["all_gates_passed"])


if __name__ == "__main__":
    unittest.main()
