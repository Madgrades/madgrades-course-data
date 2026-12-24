#!/usr/bin/env python3
"""Unit tests for scripts/vet_pr.py."""

from __future__ import annotations

import csv
import json
import subprocess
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
] + [col for gt in vet_pr.GRADE_TYPES for col in (f"{gt}_pct", f"{gt}_count")]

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
            make_grade_row(
                cnum="299", cname="Independent Study", sect="001", num_grades=3, redacted=True
            ),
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
        [
            {
                "subject_code": "240",
                "abbreviation": "ENGR",
                "name": "ENGINEERING",
                "short_description": "ENGINEERING",
            }
        ],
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
            bad_redacted = make_grade_row(
                cnum="299", cname="Independent Study", num_grades=3, redacted=True
            )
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
                [
                    {
                        "term_code": "1214",
                        "subject_code": "240",
                        "course_number": "101",
                        "section": "001",
                    }
                ],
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

    def test_deleted_term_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root)
            for rel_path in changed:
                if "1214" in rel_path:
                    (root / rel_path).unlink()
            report = vet_pr.vet_repository(root, changed)
            self.assertFalse(report.auto_merge_eligible)
            gate = {g.name: g for g in report.gates}["No >15% row drop vs prior same-season term"]
            self.assertFalse(gate.passed)
            self.assertIn("term 1214: raw/1214-PDGR.csv was deleted", gate.details)

    def test_emptied_term_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root)
            for rel_path, header in (
                ("raw/1214-PDGR.csv", GRADES_HEADER),
                ("clean/grades/1214.csv", GRADES_HEADER),
            ):
                write_csv(root / rel_path, header, [])
            report = vet_pr.vet_repository(root, changed)
            self.assertFalse(report.auto_merge_eligible)
            gate = {g.name: g for g in report.gates}["No >15% row drop vs prior same-season term"]
            self.assertFalse(gate.passed)

    def test_emptied_first_term_of_a_season_fails(self) -> None:
        # With no earlier term of the season, there is no row count to compare with.
        for rel_path, header in (
            ("raw/1214-PDGR.csv", GRADES_HEADER),
            ("clean/grades/1214.csv", GRADES_HEADER),
            ("raw/1214-DIR.csv", DIR_HEADER),
            ("clean/dir/1214.csv", DIR_HEADER),
        ):
            with self.subTest(rel_path), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                changed = populate_valid_repo(root)
                for earlier in root.rglob("1204*.csv"):
                    earlier.unlink()
                self.assertTrue(vet_pr.vet_repository(root, changed).auto_merge_eligible)
                write_csv(root / rel_path, header, [])
                report = vet_pr.vet_repository(root, changed)
                self.assertFalse(report.auto_merge_eligible)
                gate = {g.name: g for g in report.gates}[
                    "No >15% row drop vs prior same-season term"
                ]
                self.assertIn(f"term 1214: {rel_path} has no rows", gate.details)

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


RAW_DIR_HEADER = [
    "TERM",
    "SUBJECT",
    "SESS",
    "CAT",
    "COMP",
    "SECT",
    "OFFER",
    "EMPLID",
    "PDF_PAGE_NUMBER",
]
CLEAN_DIR_HEADER = list(vet_pr.SECTION_KEY) + ["instructor_id", "instructor_name", "source"]
SECTIONS_HEADER = list(vet_pr.SECTION_KEY) + ["academic_group_code", "total_enrollment"]

# Each DIR line of term 1214: course, instructor, PDF page. 240-101 has two lines.
DIR_LINES = [
    ("101", "0001234567", "1"),
    ("101", "0007654321", "1"),
    ("202", "0001234567", "2"),
    ("299", "0001234567", "2"),
]


def section_key(term: int, cnum: str) -> dict[str, str]:
    return {
        "term_code": str(term),
        "subject_code": "240",
        "course_number": cnum,
        "offer": "1",
        "session": "A1",
        "component": "LEC",
        "section": "001",
    }


def write_dir_files(root: Path, term: int) -> None:
    """raw and clean DIR files whose lines the sections source columns cite."""
    raw_rows = []
    clean_rows = []
    for i, (cnum, iid, page) in enumerate(DIR_LINES):
        raw_rows.append(
            {
                "TERM": str(term),
                "SUBJECT": "ENGINEERING (240)",
                "SESS": "A1",
                "CAT": cnum,
                "COMP": "LEC",
                "SECT": "001",
                "OFFER": "1",
                "EMPLID": iid,
                "PDF_PAGE_NUMBER": page,
            }
        )
        clean_rows.append(
            section_key(term, cnum)
            | {
                "instructor_id": iid,
                "instructor_name": "JANE DOE",
                "source": f"{term}-DIR.csv:{i + 2} (page {page})",
            }
        )
    write_csv(root / "raw" / f"{term}-DIR.csv", RAW_DIR_HEADER, raw_rows)
    write_csv(root / "clean" / "dir" / f"{term}.csv", CLEAN_DIR_HEADER, clean_rows)


def sections_rows(term: int, *, with_sources: bool) -> list[dict[str, str]]:
    """One row per section; with_sources adds where its first DIR line is."""
    first = {"101": ("1", "2"), "202": ("2", "4"), "299": ("2", "5")}
    rows = []
    for cnum in ("101", "202", "299"):
        row = section_key(term, cnum) | {"academic_group_code": "EGR", "total_enrollment": "20"}
        if with_sources:
            page, line = first[cnum]
            row |= {"pdf_page": page, "raw_csv_line": line, "clean_csv_line": line}
        rows.append(row)
    return rows


def write_sections(root: Path, term: int, rows: list[dict[str, str]]) -> None:
    write_csv(root / "tables" / "sections" / f"{term}.csv", list(rows[0]), rows)


def git(root: Path, *args: str) -> None:
    subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@t",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        check=True,
        capture_output=True,
    )


def commit_base_with_preexisting_finding(root: Path, term: int = 1214) -> None:
    """A base commit whose term has a leaked footnote in its grades, as some real terms do."""
    populate_valid_repo(root, term)
    for t in (term - 10, term):
        write_dir_files(root, t)
        write_sections(root, t, sections_rows(t, with_sources=False))
    rows = [
        make_grade_row(cnum="101", cname="Spec Topics:Philos-Freshmen"),
        make_grade_row(cnum="202", cname="Statics"),
        make_grade_row(cnum="299", cname="Independent Study", num_grades=3, redacted=True),
    ]
    write_csv(root / "raw" / f"{term}-PDGR.csv", GRADES_HEADER, rows)
    write_csv(root / "clean" / "grades" / f"{term}.csv", GRADES_HEADER, rows)
    git(root, "init", "-q")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "base")


class TestSectionsColumnAdditions(unittest.TestCase):
    """A sections file that gains columns gets its old columns and new ones checked."""

    CHANGED = ["tables/sections/1214.csv"]

    def vet(self, root: Path, changed: list[str] | None = None) -> vet_pr.VetReport:
        return vet_pr.vet_repository(root, changed or self.CHANGED, base_ref="HEAD")

    def test_valid_new_columns_pass_and_list_preexisting_findings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            commit_base_with_preexisting_finding(root)
            write_sections(root, 1214, sections_rows(1214, with_sources=True))

            report = self.vet(root)

            gates = {g.name: g for g in report.gates}
            self.assertTrue(report.all_gates_passed, [g for g in report.gates if not g.passed])
            self.assertTrue(gates[vet_pr.GATE_SECTIONS_OLD_COLUMNS].passed)
            self.assertTrue(gates[vet_pr.GATE_SECTIONS_NEW_COLUMNS].passed)
            self.assertEqual(report.columns_only_terms, (1214,))
            (change,) = report.sections_column_changes
            self.assertEqual(change.added_columns, ("pdf_page", "raw_csv_line", "clean_csv_line"))
            self.assertEqual(
                change.blanks, (("pdf_page", 0), ("raw_csv_line", 0), ("clean_csv_line", 0))
            )
            preexisting = {g.name: g for g in report.preexisting_findings}
            self.assertEqual(list(preexisting), [vet_pr.GATE_LEAKED])
            self.assertIn("Spec Topics:Philos-Freshmen", preexisting[vet_pr.GATE_LEAKED].details[0])
            md = vet_pr.render_markdown(report)
            self.assertIn("Course Data Vetting Scorecard: PASS", md)
            self.assertIn("### Pre-existing, unchanged findings", md)
            self.assertIn("Spec Topics:Philos-Freshmen", md)

    def test_line_of_another_section_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            commit_base_with_preexisting_finding(root)
            rows = sections_rows(1214, with_sources=True)
            rows[0]["raw_csv_line"] = "4"  # 240-202's line, not 240-101's.
            write_sections(root, 1214, rows)

            report = self.vet(root)

            gate = {g.name: g for g in report.gates}[vet_pr.GATE_SECTIONS_NEW_COLUMNS]
            self.assertFalse(report.all_gates_passed)
            self.assertFalse(gate.passed)
            self.assertIn("raw_csv_line 4 is section", "\n".join(gate.details))

    def test_line_past_the_file_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            commit_base_with_preexisting_finding(root)
            rows = sections_rows(1214, with_sources=True)
            rows[2]["clean_csv_line"] = "99"
            write_sections(root, 1214, rows)

            report = self.vet(root)

            gate = {g.name: g for g in report.gates}[vet_pr.GATE_SECTIONS_NEW_COLUMNS]
            self.assertFalse(gate.passed)
            self.assertIn("clean_csv_line 99 is past", "\n".join(gate.details))

    def test_blank_where_the_source_has_a_line_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            commit_base_with_preexisting_finding(root)
            rows = sections_rows(1214, with_sources=True)
            rows[1]["pdf_page"] = ""
            write_sections(root, 1214, rows)

            report = self.vet(root)

            gate = {g.name: g for g in report.gates}[vet_pr.GATE_SECTIONS_NEW_COLUMNS]
            self.assertFalse(gate.passed)
            self.assertIn(
                "blank pdf_page, but its clean line cites page 2", "\n".join(gate.details)
            )
            (change,) = report.sections_column_changes
            self.assertIn(("pdf_page", 1), change.blanks)

    def test_old_column_change_runs_full_checks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            commit_base_with_preexisting_finding(root)
            rows = sections_rows(1214, with_sources=True)
            rows[0]["total_enrollment"] = "21"
            write_sections(root, 1214, rows)

            report = self.vet(root)

            gates = {g.name: g for g in report.gates}
            self.assertFalse(report.all_gates_passed)
            self.assertFalse(gates[vet_pr.GATE_SECTIONS_OLD_COLUMNS].passed)
            self.assertIn("'20' became '21'", gates[vet_pr.GATE_SECTIONS_OLD_COLUMNS].details[0])
            self.assertTrue(gates[vet_pr.GATE_SECTIONS_NEW_COLUMNS].passed)
            self.assertEqual(report.columns_only_terms, ())
            self.assertEqual(report.preexisting_findings, ())
            self.assertFalse(gates[vet_pr.GATE_LEAKED].passed)

    def test_other_term_file_change_runs_full_checks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            commit_base_with_preexisting_finding(root)
            write_sections(root, 1214, sections_rows(1214, with_sources=True))

            report = self.vet(root, self.CHANGED + ["clean/grades/1214.csv"])

            gates = {g.name: g for g in report.gates}
            self.assertEqual(report.columns_only_terms, ())
            self.assertFalse(gates[vet_pr.GATE_LEAKED].passed)

    def test_sections_without_new_columns_runs_full_checks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            commit_base_with_preexisting_finding(root)
            rows = sections_rows(1214, with_sources=False)
            rows[0]["total_enrollment"] = "21"
            write_sections(root, 1214, rows)

            report = self.vet(root)

            gates = {g.name: g for g in report.gates}
            self.assertEqual(report.sections_column_changes, ())
            self.assertNotIn(vet_pr.GATE_SECTIONS_OLD_COLUMNS, gates)
            self.assertFalse(gates[vet_pr.GATE_LEAKED].passed)

    def test_unknown_new_column_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            commit_base_with_preexisting_finding(root)
            rows = [r | {"note": "x"} for r in sections_rows(1214, with_sources=True)]
            write_sections(root, 1214, rows)

            gate = {g.name: g for g in self.vet(root).gates}[vet_pr.GATE_SECTIONS_NEW_COLUMNS]

            self.assertFalse(gate.passed)
            self.assertIn("no check for the new column 'note'", gate.details[0])

    def test_later_line_of_the_same_section_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            commit_base_with_preexisting_finding(root)
            rows = sections_rows(1214, with_sources=True)
            rows[0] |= {"raw_csv_line": "3", "clean_csv_line": "3"}  # 240-101's second line.
            write_sections(root, 1214, rows)

            gate = {g.name: g for g in self.vet(root).gates}[vet_pr.GATE_SECTIONS_NEW_COLUMNS]

            self.assertFalse(gate.passed)
            self.assertIn("is not the section's first line (2)", "\n".join(gate.details))

    def test_page_other_than_the_raw_lines_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            commit_base_with_preexisting_finding(root)
            rows = sections_rows(1214, with_sources=True)
            rows[1]["pdf_page"] = "3"
            write_sections(root, 1214, rows)

            gate = {g.name: g for g in self.vet(root).gates}[vet_pr.GATE_SECTIONS_NEW_COLUMNS]

            self.assertFalse(gate.passed)
            details = "\n".join(gate.details)
            self.assertIn("pdf_page 3, but its clean line cites page 2", details)
            self.assertIn("pdf_page 3, but its raw line is on page '2'", details)

    def test_raw_headers_of_older_reports_are_read_by_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            commit_base_with_preexisting_finding(root)
            # Like raw/1124-DIR.csv: other header names, spaced subject code, no OFFER column.
            raw_path = root / "raw" / "1214-DIR.csv"
            with raw_path.open(newline="", encoding="utf-8") as f:
                raw_rows = list(csv.DictReader(f))
            renamed = {
                "SESS": "Session",
                "CAT": "Category",
                "COMP": "Component",
                "SECT": "Section",
                "PDF_PAGE_NUMBER": "PDF Page Number",
            }
            raw_rows = [
                {renamed.get(k, k): v for k, v in r.items() if k != "OFFER"}
                | {"SUBJECT": "ENGINEERING ( 240 )"}
                for r in raw_rows
            ]
            write_csv(raw_path, list(raw_rows[0]), raw_rows)
            for path in (root / "clean" / "dir" / "1214.csv",):
                with path.open(newline="", encoding="utf-8") as f:
                    clean_rows = [r | {"offer": ""} for r in csv.DictReader(f)]
                write_csv(path, CLEAN_DIR_HEADER, clean_rows)
            base_rows = [r | {"offer": ""} for r in sections_rows(1214, with_sources=False)]
            write_sections(root, 1214, base_rows)
            git(root, "commit", "-q", "-am", "older raw headers")
            write_sections(
                root, 1214, [r | {"offer": ""} for r in sections_rows(1214, with_sources=True)]
            )

            report = self.vet(root)

            gate = {g.name: g for g in report.gates}[vet_pr.GATE_SECTIONS_NEW_COLUMNS]
            self.assertTrue(gate.passed, gate.details)

    def test_reordered_old_columns_run_full_checks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            commit_base_with_preexisting_finding(root)
            rows = sections_rows(1214, with_sources=True)
            reordered = [{"total_enrollment": r["total_enrollment"]} | r for r in rows]
            write_sections(root, 1214, reordered)

            report = self.vet(root)

            self.assertEqual(report.sections_column_changes, ())
            self.assertFalse({g.name: g for g in report.gates}[vet_pr.GATE_LEAKED].passed)

    def test_unlisted_change_to_the_terms_files_runs_full_checks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            commit_base_with_preexisting_finding(root)
            write_sections(root, 1214, sections_rows(1214, with_sources=True))
            # As a rename would: the grades file moves, and only the new path is listed.
            (root / "clean" / "grades" / "1214.csv").rename(root / "clean" / "grades.csv")

            report = self.vet(root, self.CHANGED + ["clean/grades.csv"])

            self.assertEqual(report.columns_only_terms, ())
            self.assertFalse(report.all_gates_passed)

    def test_findings_stay_with_their_term(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            commit_base_with_preexisting_finding(root)
            for t in (1204, 1214):
                write_sections(root, t, sections_rows(t, with_sources=True))
            rows = [
                make_grade_row(cnum="101", cname="Intro Engineering"),
                make_grade_row(cnum="202", cname="Course Total"),
                make_grade_row(cnum="299", cname="Independent Study", num_grades=3, redacted=True),
            ]
            write_csv(root / "clean" / "grades" / "1204.csv", GRADES_HEADER, rows)
            write_csv(root / "raw" / "1204-PDGR.csv", GRADES_HEADER, rows)
            changed = [
                "tables/sections/1204.csv",
                "tables/sections/1214.csv",
                "clean/grades/1204.csv",
                "raw/1204-PDGR.csv",
            ]

            report = self.vet(root, changed)

            self.assertEqual(report.columns_only_terms, (1214,))
            gate = {g.name: g for g in report.gates}[vet_pr.GATE_LEAKED]
            self.assertFalse(gate.passed)
            self.assertTrue(all("term 1204" in d for d in gate.details), gate.details)
            (pre,) = report.preexisting_findings
            self.assertTrue(all("term 1214" in d for d in pre.details), pre.details)

    def test_cli_json_includes_sections_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            commit_base_with_preexisting_finding(root)
            write_sections(root, 1214, sections_rows(1214, with_sources=True))
            json_out = root / "out" / "summary.json"
            md_out = root / "out" / "scorecard.md"

            rc = vet_pr.main(
                [
                    "--repo",
                    str(root),
                    "--base-ref",
                    "HEAD",
                    "--changed-files",
                    ",".join(self.CHANGED),
                    "--json-out",
                    str(json_out),
                    "--markdown-out",
                    str(md_out),
                ]
            )

            self.assertEqual(rc, 0)
            data = json.loads(json_out.read_text(encoding="utf-8"))
            self.assertEqual(data["columns_only_terms"], [1214])
            self.assertEqual(data["sections_column_changes"][0]["new_column_problem_count"], 0)
            self.assertEqual(data["preexisting_findings"][0]["name"], vet_pr.GATE_LEAKED)


PHILOS = "Spec Topics:Philos-Freshmen"
EVIDENCE = {
    "pdf": "grades/1214-grades.pdf",
    "archive_rev": "3390783",
    "quote": f"{PHILOS} 104 001 19 3.500",
}


def leaked_exception(**overrides: object) -> dict[str, object]:
    exc: dict[str, object] = {
        "gate": "leaked_text",
        "check": vet_pr.CHECK_SUSPICIOUS,
        "term": 1214,
        "report": "PDGR",
        "page": 272,
        "subject_code": "240",
        "course_number": "104",
        "section": "001",
        "field": "course_name",
        "value": PHILOS,
        "evidence": dict(EVIDENCE),
    }
    exc.update(overrides)
    return exc


def write_verified(
    root: Path,
    exceptions: list[dict[str, object]],
    layouts: list[dict[str, object]] | None = None,
) -> None:
    path = root / vet_pr.VERIFIED_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"exceptions": exceptions, "report_layouts": layouts or []}), encoding="utf-8"
    )


def grade_on_page(page: int, **kwargs: object) -> dict[str, str]:
    row = make_grade_row(**kwargs)  # type: ignore[arg-type]
    row["source"] = f"1214-PDGR.csv:{page * 10} (page {page})"
    return row


def write_term_grades(root: Path, rows: list[dict[str, str]], term: int = 1214) -> None:
    write_csv(root / "raw" / f"{term}-PDGR.csv", GRADES_HEADER, rows)
    write_csv(root / "clean" / "grades" / f"{term}.csv", GRADES_HEADER, rows)


def philos_rows(*, cname: str = PHILOS, page: int = 272) -> list[dict[str, str]]:
    return [
        grade_on_page(10, cnum="101", cname="Intro Engineering"),
        grade_on_page(page, cnum="104", cname=cname, sect="001"),
        grade_on_page(20, cnum="202", cname="Statics"),
    ]


def gates_by_name(report: vet_pr.VetReport) -> dict[str, vet_pr.GateResult]:
    return {g.name: g for g in report.gates}


class TestVerifiedExceptions(unittest.TestCase):
    def test_excepted_row_passes_and_is_counted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root)
            write_term_grades(root, philos_rows())
            write_verified(root, [leaked_exception()])
            report = vet_pr.vet_repository(root, changed)
            gates = gates_by_name(report)
            self.assertTrue(report.all_gates_passed, gates)
            self.assertIn("1 excused by verified exceptions", gates[vet_pr.GATE_LEAKED].summary)
            self.assertEqual(report.excused_counts, ((vet_pr.GATE_LEAKED, 1),))
            self.assertIn(
                "**Excused by verified exceptions:** 1 findings", vet_pr.render_markdown(report)
            )

    def test_without_the_exception_the_row_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root)
            write_term_grades(root, philos_rows())
            report = vet_pr.vet_repository(root, changed)
            self.assertFalse(gates_by_name(report)[vet_pr.GATE_LEAKED].passed)

    def test_changed_value_fails_and_the_exception_is_stale(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root)
            write_term_grades(root, philos_rows(cname=f"{PHILOS} Seminar"))
            write_verified(root, [leaked_exception()])
            report = vet_pr.vet_repository(root, changed)
            gates = gates_by_name(report)
            self.assertFalse(gates[vet_pr.GATE_LEAKED].passed)
            self.assertFalse(gates[vet_pr.GATE_VERIFIED].passed)
            self.assertIn("stale", " ".join(gates[vet_pr.GATE_VERIFIED].details))
            self.assertEqual(report.excused_counts, ())

    def test_row_on_another_page_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root)
            write_term_grades(root, philos_rows(page=273))
            write_verified(root, [leaked_exception()])
            report = vet_pr.vet_repository(root, changed)
            gates = gates_by_name(report)
            self.assertFalse(gates[vet_pr.GATE_LEAKED].passed)
            self.assertFalse(gates[vet_pr.GATE_VERIFIED].passed)

    def test_stale_exception_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root)
            write_term_grades(root, philos_rows())
            write_verified(root, [leaked_exception(), leaked_exception(section="009")])
            report = vet_pr.vet_repository(root, changed)
            gates = gates_by_name(report)
            self.assertTrue(gates[vet_pr.GATE_LEAKED].passed)
            self.assertFalse(gates[vet_pr.GATE_VERIFIED].passed)
            self.assertIn("s=009", gates[vet_pr.GATE_VERIFIED].details[0])

    def test_stale_exception_fails_even_when_its_term_is_not_vetted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            populate_valid_repo(root)
            write_term_grades(root, philos_rows())
            write_verified(root, [leaked_exception(term=1204)])
            report = vet_pr.vet_repository(root, [vet_pr.VERIFIED_PATH])
            self.assertFalse(gates_by_name(report)[vet_pr.GATE_VERIFIED].passed)

    def test_new_unlisted_instance_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root)
            rows = philos_rows()
            rows.insert(2, grade_on_page(272, cnum="104", cname=PHILOS, sect="002"))
            write_term_grades(root, rows)
            write_verified(root, [leaked_exception()])
            report = vet_pr.vet_repository(root, changed)
            gate = gates_by_name(report)[vet_pr.GATE_LEAKED]
            self.assertFalse(gate.passed)
            self.assertEqual(gate.summary, "1 rows (1 excused by verified exceptions)")
            self.assertIn("1214-PDGR.csv:2720 (page 272)", gate.details[0])
            self.assertTrue(gates_by_name(report)[vet_pr.GATE_VERIFIED].passed)

    def test_identical_rows_are_not_excused_by_one_exception(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root)
            rows = philos_rows()
            rows.insert(2, dict(rows[1]))
            write_term_grades(root, rows)
            write_verified(root, [leaked_exception()])
            report = vet_pr.vet_repository(root, changed)
            gates = gates_by_name(report)
            self.assertFalse(gates[vet_pr.GATE_LEAKED].passed)
            self.assertFalse(gates[vet_pr.GATE_VERIFIED].passed)

    def test_exception_without_evidence_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root)
            write_term_grades(root, philos_rows())
            no_quote = leaked_exception()
            no_quote["evidence"] = {"pdf": "grades/1214-grades.pdf", "archive_rev": "3390783"}
            write_verified(root, [no_quote])
            report = vet_pr.vet_repository(root, changed)
            gates = gates_by_name(report)
            self.assertFalse(gates[vet_pr.GATE_LEAKED].passed)
            self.assertFalse(gates[vet_pr.GATE_VERIFIED].passed)

    def test_excepted_title_bleed_passes_and_a_changed_next_course_fails(self) -> None:
        for next_cname, passes in (("Statics", True), ("Dynamics", False)):
            with self.subTest(next_cname=next_cname), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                changed = populate_valid_repo(root)
                rows = [
                    grade_on_page(5, cnum="101", cname="Statics"),
                    grade_on_page(5, cnum="202", cname=next_cname),
                    grade_on_page(5, cnum="299", cname="Independent Study"),
                ]
                write_term_grades(root, rows)
                bleed = leaked_exception(
                    gate="title_bleed",
                    check=vet_pr.CHECK_BLEED,
                    page=5,
                    course_number="101",
                    value="Statics",
                    next_course_number="202",
                )
                write_verified(root, [bleed])
                gates = gates_by_name(vet_pr.vet_repository(root, changed))
                self.assertTrue(gates[vet_pr.GATE_BLEED].passed)
                self.assertEqual(gates[vet_pr.GATE_VERIFIED].passed, passes)

    def test_excepted_blank_instructor_passes_and_another_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root)
            dirs = [
                make_dir_row(cnum="101", iid="0002634796", iname=""),
                make_dir_row(cnum="202"),
                make_dir_row(cnum="299"),
            ]
            for row in dirs:
                row["source"] = "1214-DIR.csv:3218 (page 123)"
            write_csv(root / "raw" / "1214-DIR.csv", DIR_HEADER, dirs)
            write_csv(root / "clean" / "dir" / "1214.csv", DIR_HEADER, dirs)
            blank = leaked_exception(
                gate="blank_instructor",
                check=vet_pr.CHECK_BLANK_INSTRUCTOR,
                report="DIR",
                page=123,
                course_number="101",
                component="LEC",
                field="instructor_name",
                value="",
                instructor_id="0002634796",
            )
            write_verified(root, [blank])
            gates = gates_by_name(vet_pr.vet_repository(root, changed))
            self.assertTrue(gates[vet_pr.GATE_BLANK_INSTRUCTOR].passed)
            self.assertTrue(gates[vet_pr.GATE_VERIFIED].passed)

            dirs[1]["instructor_name"] = ""
            write_csv(root / "clean" / "dir" / "1214.csv", DIR_HEADER, dirs)
            gates = gates_by_name(vet_pr.vet_repository(root, changed))
            self.assertFalse(gates[vet_pr.GATE_BLANK_INSTRUCTOR].passed)
            self.assertIn("1 excused", gates[vet_pr.GATE_BLANK_INSTRUCTOR].summary)


DISCUSSION_LAYOUT = {
    "term": 1032,
    "report": "PDGR",
    "layout": "discussion sections",
    "page": 1,
    "evidence": {
        "pdf": "grades/1032-grades.pdf",
        "archive_rev": "3390783",
        "quote": "306 001 305 1 2.000 ... 306 001 308 2 1.250",
    },
}


def write_fall_terms(root: Path, rows_by_term: dict[int, int]) -> None:
    for term, n in rows_by_term.items():
        rows = [make_grade_row(cnum=str(100 + i), cname=f"Course {i}") for i in range(n)]
        write_csv(root / "raw" / f"{term}-PDGR.csv", GRADES_HEADER, rows)
        write_csv(root / "clean" / "grades" / f"{term}.csv", GRADES_HEADER, rows)


class TestVerifiedExceptionChecks(unittest.TestCase):
    def vet_with(self, exc: dict[str, object]) -> dict[str, vet_pr.GateResult]:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            changed = populate_valid_repo(root)
            write_term_grades(root, philos_rows())
            write_verified(root, [exc])
            return gates_by_name(vet_pr.vet_repository(root, changed))

    def test_check_of_another_gate_fails(self) -> None:
        gates = self.vet_with(leaked_exception(check=vet_pr.CHECK_BLEED))
        self.assertFalse(gates[vet_pr.GATE_LEAKED].passed)
        self.assertFalse(gates[vet_pr.GATE_VERIFIED].passed)

    def test_value_its_check_does_not_flag_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            populate_valid_repo(root)
            write_term_grades(root, philos_rows(cname="Spec Topics:Philosophy"))
            write_verified(root, [leaked_exception(value="Spec Topics:Philosophy")])
            report = vet_pr.vet_repository(root, [vet_pr.VERIFIED_PATH])
            self.assertFalse(gates_by_name(report)[vet_pr.GATE_VERIFIED].passed)

    def test_excuses_a_preexisting_finding_too(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            populate_valid_repo(root)
            write_term_grades(root, philos_rows())
            write_verified(root, [leaked_exception()])
            report = vet_pr.vet_repository(root, [], all_terms=True)
            self.assertEqual(report.excused_counts, ((vet_pr.GATE_LEAKED, 1),))
            self.assertTrue(report.all_gates_passed, report.gates)

    def test_malformed_top_level_fails_without_a_crash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            populate_valid_repo(root)
            path = root / vet_pr.VERIFIED_PATH
            path.parent.mkdir(parents=True)
            path.write_text('{"exceptions": null}', encoding="utf-8")
            report = vet_pr.vet_repository(root, [vet_pr.VERIFIED_PATH])
            self.assertFalse(gates_by_name(report)[vet_pr.GATE_VERIFIED].passed)


class TestReportLayouts(unittest.TestCase):
    """1032's PDGR lists grades by discussion section, so it has more rows than its neighbors."""

    def vet_1042(self, rows_by_term: dict[int, int], layouts: list) -> vet_pr.GateResult:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_fall_terms(root, rows_by_term)
            write_verified(root, [], layouts)
            report = vet_pr.vet_repository(root, ["raw/1042-PDGR.csv", "clean/grades/1042.csv"])
            self.assertTrue(gates_by_name(report)[vet_pr.GATE_VERIFIED].passed)
            return gates_by_name(report)[vet_pr.GATE_ROW_DROP]

    def test_drop_after_a_different_layout_compares_with_the_same_layout(self) -> None:
        rows = {1022: 90, 1032: 120, 1042: 91}
        self.assertFalse(self.vet_1042(rows, []).passed)
        self.assertTrue(self.vet_1042(rows, [DISCUSSION_LAYOUT]).passed)

    def test_real_drop_between_same_layout_terms_still_fails(self) -> None:
        gate = self.vet_1042({1022: 100, 1032: 120, 1042: 84}, [DISCUSSION_LAYOUT])
        self.assertFalse(gate.passed)
        self.assertIn("vs 100 in 1022 (-16.0%)", gate.summary)

    def test_term_with_no_earlier_same_layout_term_compares_with_the_nearest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_fall_terms(root, {1022: 100, 1032: 80})
            write_verified(root, [], [DISCUSSION_LAYOUT])
            report = vet_pr.vet_repository(root, ["clean/grades/1032.csv"])
            self.assertFalse(gates_by_name(report)[vet_pr.GATE_ROW_DROP].passed)

    def test_listing_the_default_layout_fails(self) -> None:
        default = dict(DISCUSSION_LAYOUT, layout=vet_pr.DEFAULT_REPORT_LAYOUT)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_fall_terms(root, {1022: 100, 1032: 100})
            write_verified(root, [], [default])
            report = vet_pr.vet_repository(root, ["clean/grades/1032.csv"])
            self.assertFalse(gates_by_name(report)[vet_pr.GATE_VERIFIED].passed)


    def test_layout_for_a_term_with_no_data_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_fall_terms(root, {1022: 100, 1042: 100})
            write_verified(root, [], [DISCUSSION_LAYOUT])
            report = vet_pr.vet_repository(root, ["clean/grades/1042.csv"])
            self.assertFalse(gates_by_name(report)[vet_pr.GATE_VERIFIED].passed)


class TestCheckedInVerifiedFile(unittest.TestCase):
    def test_every_entry_parses_and_cites_its_evidence(self) -> None:
        path = Path(__file__).resolve().parent / "vet_verified.json"
        verified = vet_pr.load_verified(path)
        self.assertEqual(verified.problems, ())
        self.assertGreater(len(verified.exceptions), 0)
        for exc in verified.exceptions:
            kind = "grades" if exc.key.report == "PDGR" else "dir"
            self.assertEqual(exc.pdf, f"{kind}/{exc.key.term}-{kind}.pdf")
            self.assertTrue(exc.quote.strip())


if __name__ == "__main__":
    unittest.main()
