#!/usr/bin/env python3
"""Unit tests for scripts/reread_pdfs.py, on report pages as pdftotext prints them."""

from __future__ import annotations

import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import reread_pdfs as reread  # noqa: E402

TERM = 1264
HEADING = "Section   #    Ave   A   AB   B   BC   C   D   F   S   U   CR   N   P   I   NW   NR   Other"


def cells(**percents: str) -> str:
    return "  ".join(percents.get(g, ".") for g in reread.GRADES)


GRADES_PAGE = f"""TERM : 1264                Percentage Distribution of Grades
Spring 2025-2026      University of Wisconsin - Madison
                             (Non-Cross Listed)

ALS

AGRICULTURAL ECONOMICS {HEADING}
 108 A A E                                               Grades GPA
                                        215 001               20   3.500 {cells(a="50.0", b="50.0")}
                                        215 002               10   4.000 {cells(a="100.0")}
  Intro to Economics                     Course Total         30   3.667 {cells(a="66.7", b="33.3")}
  The Real Estate Process               306 001                3      ***
                                         Dept. Total          33   3.667 {cells(a="69.7", b="30.3")}
ALS                                      College Total        33   3.667 {cells(a="69.7", b="30.3")}

May 28, 2026                                                Page 1 of 1
"""


def percents(**values: float) -> tuple[float, ...]:
    return tuple(values.get(g, 0.0) for g in reread.GRADES)


GRADE_ROWS = [
    reread.GradeRow(1, "ALS", "108", 215, "001", 20, 3.5, percents(a=50.0, b=50.0)),
    reread.GradeRow(1, "ALS", "108", 215, "002", 10, 4.0, percents(a=100.0)),
    reread.GradeRow(1, "ALS", "108", 306, "001", 3, None, None),
]

SCHEDULE_PAGE = """TERM: 1264
SUBJECT: AGRICULTURAL ECONOMICS (108)
SESS   CAT   COMP   SECT   OFFER       Time        M   T   W   FACILITY   ENRN    TOT    EMPLID

A1     215   LEC    001      1     09:00 - 11:00   M           0114 0243           20    0000000001   P / A TEACHER
A1     215   LEC    002      1     09:00 - 11:00   M           0114 0243           10    0000000002   P / B TEACHER
A1     306   IND    003      1           -                                          3
                                                                                 Page 1 of 1
"""
SCHEDULE_ROWS = {
    reread.ScheduleRow(1, "108", 215, "LEC", "001", ("09:00", "11:00"), 20, "0000000001"),
    reread.ScheduleRow(1, "108", 215, "LEC", "002", ("09:00", "11:00"), 10, "0000000002"),
    reread.ScheduleRow(1, "108", 306, "IND", "003", (), 3, ""),
}


SCHEDULE_NAMES = {"0000000001": {"A TEACHER"}, "0000000002": {"B TEACHER"}, "": {""}}


class GradesTest(unittest.TestCase):
    def checks(self, text: str = GRADES_PAGE, rows=GRADE_ROWS, term: int = TERM) -> set[str]:
        return {p.check for p in reread.compare_grades(text, list(rows), term)[1]}

    def test_the_same_rows_pass(self):
        read, problems = reread.compare_grades(GRADES_PAGE, GRADE_ROWS, TERM)
        self.assertEqual((read, problems), (3, []))

    def test_a_percentage_a_tenth_off_fails(self):
        rows = [replace(GRADE_ROWS[0], percents=percents(a=50.1, b=50.0)), *GRADE_ROWS[1:]]
        self.assertIn("grade rows", self.checks(rows=rows))

    def test_a_lost_row_fails(self):
        self.assertIn("grade rows", self.checks(rows=GRADE_ROWS[1:]))

    def test_a_row_under_another_course_fails(self):
        self.assertIn("grade rows", self.checks(rows=[replace(GRADE_ROWS[0], number=306), *GRADE_ROWS[1:]]))

    def test_a_row_under_another_college_fails_its_total(self):
        rows = [replace(GRADE_ROWS[0], college="L&S"), *GRADE_ROWS[1:]]
        self.assertEqual(self.checks(rows=rows), {"printed totals"})

    def test_a_row_neither_reader_sees_fails_the_printed_total(self):
        page = GRADES_PAGE.replace("215 002  ", "215 00A2B")
        self.assertEqual(self.checks(page, [GRADE_ROWS[0], GRADE_ROWS[2]]), {"printed totals", "unread lines"})

    def test_an_unread_line_with_numbers_fails(self):
        self.assertEqual(self.checks(GRADES_PAGE + "\n 215 00A2B 9 9 9\n"), {"unread lines"})

    def test_swapped_column_headings_fail(self):
        self.assertEqual(self.checks(GRADES_PAGE.replace("S   U", "U   S")), {"column headings"})

    def test_an_empty_table_or_pdf_fails(self):
        self.assertEqual(self.checks(rows=[]), {"grade rows"})
        self.assertEqual(self.checks(text=""), {"grade rows"})

    def test_fall_2002_gpas_with_a_d_are_blank(self):
        line = f"                  215 001     20   3.500 {cells(a='50.0', d='50.0')}"
        page = f"{HEADING}\n 108 A A E   Grades GPA\n{line}\n"
        row = reread.printed_row(reread.read_grade_lines(page, 1032)[-1], 1032)
        self.assertIsNone(row.gpa)

    def test_messages_leave_out_what_a_total_says_about_redacted_grades(self):
        page = GRADES_PAGE.replace("69.7", "10.0")
        messages = [p.message for p in reread.compare_grades(page, GRADE_ROWS, TERM)[1]]
        self.assertTrue(messages)
        for message in messages:
            self.assertNotIn("%", message)
            self.assertNotIn("10.0", message)


class ScheduleTest(unittest.TestCase):
    def problems(self, held, term: int = TERM, text: str = SCHEDULE_PAGE) -> list[reread.Problem]:
        return reread.compare_schedule(text, reread.Schedule(held, SCHEDULE_NAMES, []), term)[1]

    def test_the_same_rows_pass(self):
        self.assertEqual(self.problems(SCHEDULE_ROWS), [])

    def test_swapped_instructors_fail_without_printing_them(self):
        a, b, c = sorted(SCHEDULE_ROWS, key=lambda r: (r.number, r.section))
        held = {replace(a, instructor=b.instructor), replace(b, instructor=a.instructor), c}
        problems = self.problems(held)
        self.assertEqual({p.check for p in problems}, {"schedule rows"})
        self.assertFalse([p for p in problems if "000000000" in p.message or "TEACHER" in p.message])

    def test_an_enrollment_one_off_fails(self):
        a, *rest = sorted(SCHEDULE_ROWS, key=lambda r: (r.number, r.section))
        self.assertTrue(self.problems({replace(a, enrollment=21), *rest}))

    def test_a_blank_instructor_passes_only_where_one_was_removed(self):
        a, *rest = sorted(SCHEDULE_ROWS, key=lambda r: (r.number, r.section))
        held = {replace(a, instructor=""), *rest}
        self.assertTrue(self.problems(held))
        self.assertEqual(self.problems(held, term=1082), [])

    def test_section_before_component_is_read(self):
        page = "Subject: DAIRY SCIENCE (188)\nA1   433 301 LAB  14:25  17:25  M    0   18 0000000001   A TEACHER\n"
        read = reread.read_schedule(page)
        times = ("14:25", "17:25")
        self.assertEqual(read.rows, {reread.ScheduleRow(1, "188", 433, "LAB", "301", times, 18, "0000000001")})
        self.assertEqual(read.unread_pages, [])

    def test_an_unread_row_without_an_instructor_fails(self):
        problems = self.problems(
            {r for r in SCHEDULE_ROWS if r.component != "IND"}, text=SCHEDULE_PAGE.replace("IND ", "IN1 ")
        )
        self.assertEqual([p.check for p in problems], ["unread lines"])

    def test_a_blank_or_lost_page_fails(self):
        for text in (SCHEDULE_PAGE + "\f\n\n\f x", SCHEDULE_PAGE.replace("1 of 1", "1 of 2")):
            self.assertEqual([p.check for p in self.problems(SCHEDULE_ROWS, text=text)], ["page numbers"])

    def test_pages_numbered_for_each_subject_pass(self):
        text = "\f".join(f"PAGE NUMBER:   {i}   OF   {n}" for i, n in ((1, 2), (2, 2), (1, 1)))
        self.assertEqual(list(reread.check_pages(text + "\f", "1184")), [])

    def test_shuffled_names_fail_without_printing_them(self):
        ids = [f"{i:010}" for i in range(4)]
        text = "SUBJECT: X (108)\n" + "".join(
            f"A1 215 LEC 00{i} 1 09:00 - 11:00 M 20 {emplid} P / TEACHER {i}\n" for i, emplid in enumerate(ids)
        ) + "Page 1 of 1"
        read = reread.read_schedule(text)
        self.assertEqual(reread.compare_schedule(text, read, TERM)[1], [])
        shuffled = {emplid: read.names[ids[i - 1]] for i, emplid in enumerate(ids)}
        problems = reread.compare_schedule(text, reread.Schedule(read.rows, shuffled, []), TERM)[1]
        self.assertEqual([p.check for p in problems], ["instructor names"])
        self.assertNotIn("TEACHER", problems[0].message)


class ReportsTest(unittest.TestCase):
    def test_changed_reports_come_from_each_layer_the_reading_checks(self):
        paths = ["raw/1264-DIR.csv", "clean/grades/1262.csv", "tables/grades/1262.csv", "tables/program/x.csv"]
        self.assertEqual(reread.changed_reports(paths), [("grades", 1262), ("schedule", 1264)])

    def test_a_missing_pdf_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            report = reread.check_report(Path(folder), Path(folder), "grades", TERM)
        self.assertEqual(len(report.problems), 1)

    def test_no_changed_report_passes(self):
        self.assertIn("PASS", reread.render_markdown([], []))

    def test_a_pdf_the_extractor_skipped_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            repo, archive = Path(folder, "repo"), Path(folder, "archive")
            for path in (repo / "tables/grades/1264.csv", repo / "clean/dir/1262.csv",
                         archive / "grades/1264-grades.pdf", archive / "dir/1262-dir.pdf"):  # fmt: skip
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            self.assertEqual(reread.missing_data(repo, archive), [])
            (archive / "dir/1264-dir.pdf").touch()
            missing = reread.missing_data(repo, archive)
        self.assertEqual([p.message for p in missing], ["dir/1264-dir.pdf has no clean/dir/1264.csv"])
        self.assertIn("FAIL", reread.render_markdown([], missing))


if __name__ == "__main__":
    unittest.main()
