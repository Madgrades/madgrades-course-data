#!/usr/bin/env python3
"""Reads the registrar's PDFs a second time, without the extractor, and compares every row.

The other checks compare the CSVs with each other or with a rerun of the same extractor, so a page
the extractor misreads passes them. This reads the same PDFs with poppler's pdftotext and the small
parsers below, which share no code with the extractor. For each term it checks that:

- every grade row in tables/grades is printed, on its page, with its subject, course, section,
  number of grades, GPA and all 16 percentages, and every printed row is in the table;
- each printed Course, Dept. and College Total fits the rows filed under it;
- every schedule row in clean/dir is printed, on its page, with its subject, course, component,
  section, times, enrollment and instructor, and every printed row is in the file;
- no page is missing, no line that holds numbers is left unread, and the grade columns are headed
  as expected.

It also checks that every report in the archive has its data files. It doesn't check a schedule's
days, rooms or offer numbers, or course titles.

Python 3 stdlib only, plus pdftotext (poppler-utils). Messages never print an instructor, a grade, or
a total minus its visible sections, which can expose a redacted student's grade.
"""

from __future__ import annotations

import argparse
import csv
import re
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Iterable, Iterator

GRADES: tuple[str, ...] = (
    "a", "ab", "b", "bc", "c", "d", "f", "s", "u", "cr", "n", "p", "i", "nw", "nr", "other",
)  # fmt: skip
HEADING = "A AB B BC C D F S U CR N P I NW NR Other"
# Spring and fall 2020 pooled the pandemic's SD and UD grades with S and U; the fall 2002 report
# heads NW "N".
HEADINGS_BY_TERM: dict[int, tuple[str, ...]] = {
    1032: (HEADING, HEADING.replace("NW", "N")),
    1204: (HEADING.replace(" S U ", " S/SD U/UD "),),
    1214: (HEADING.replace(" S U ", " S/SD U/UD "),),
}
# Sections with this many grades or fewer are redacted, also where the report prints them.
MAX_REDACTED = 5
# Fall 2002's GPAs count a D as a C, so the extractor's corrections blank them where there is a D.
D_AS_C_TERM = 1032
# How many schedule rows the extractor's corrections leave without an instructor, on request.
INSTRUCTORS_REMOVED: dict[int, int] = {1082: 1, 1204: 4}
# At most this many instructors in a report have a name the corrections changed.
MAX_NAMES_CORRECTED = 2
MAX_EXAMPLES = 12

# A percentage or ".", GPAs and spreadsheet errors such as "#Num!".
_CELL = r"(?:(?:100|\d{1,2})\.\d|\.(?!\d)|#\w+[!?])"
_NUMBERS = (
    r"(?P<n>\d+?)(?P<rest>\s*(?:\*\*\*.*|(?:\d\.\d{3}|\.(?!\d)|#\w+[!?]|(?<=\s)(?="
    + _CELL
    + r"))(?:\s*"
    + _CELL
    + r")*))\s*$"
)


def _section_patterns(section: str) -> tuple[re.Pattern[str], re.Pattern[str]]:
    """A section's line; the second pattern has the title run into a three-digit course number."""
    tail = r"\s+(?P<section>" + section + r")\s+" + _NUMBERS
    return (
        re.compile(r"^(?P<title>.*?)\s*(?<!\S)(?P<number>\d{1,3})" + tail),
        re.compile(r"^(?P<title>.*?\D)(?P<number>\d{3})" + tail),
    )


SECTION_LINE = _section_patterns(r"[0-9A-Z]{1,4}")
# Fall 2002 prints lecture and discussion numbers together, as in "001 305".
SECTION_LINE_1032 = _section_patterns(r"\d{2,4}(?: \d{3}(?: \d)?)?")
TOTAL_LINE = re.compile(
    r"^(?P<title>.*?)\s*(?P<kind>(?:Course|Section|Dept\.|College|Grand|University) Total)\s+"
    r"(?P<n>\d+?(?=\s|\d\.\d{3}|#|$)|#\S+?\?)(?P<rest>.*)$"
)
GRADE_SUBJECT = re.compile(r"^\s*(\d{3}|SAB)\s+(.*?)\s*Grades GPA")
COLLEGE = re.compile(
    r"University of Wisconsin[^\n]*\n(?:[^\nA-Z]*(?:Fall|Spring) \d[^\n]*\n)?"
    r"(?:\s*\(Non-Cross Listed\)[^\n]*\n)?\s*([A-Z][A-Z&]{1,3})\b"
)
COLUMNS = re.compile(r"\bA\s+AB\s+B\s+BC\b.*")
# Lines with numbers that are not grades: page headings and footings, and the note on 2020's grades.
FURNITURE = re.compile(
    r"^(?:\w+ \d\d, \d{4}(?:\s+Page \d+ of \d+)?$|Page \d+ of \d+$|TERM\s*:?\s*\d{4}\b|"
    r"(?:Fall|Spring) \d{4}-\d\d(?:\d\d)?\b|\*\*\* S/SD and U/UD: In Spring 2020 )"
)


@dataclass(frozen=True)
class Problem:
    check: str
    message: str


@dataclass
class GradeLine:
    """A section, printed total or unread line. `cells` is None when redacted."""

    kind: str
    page: int
    college: str | None
    subject: str | None
    number: str = ""
    section: str = ""
    title: str = ""
    count: str = ""
    gpa: str | None = None
    cells: list[str] | None = None


@dataclass(frozen=True)
class GradeRow:
    page: int
    college: str
    subject: str
    number: int
    section: str
    count: int
    gpa: float | None
    percents: tuple[float, ...] | None


@dataclass(frozen=True)
class ScheduleRow:
    page: int
    subject: str | None
    number: int
    component: str
    section: str
    times: tuple[str, ...]
    enrollment: int
    instructor: str


PAGE_NUMBER = re.compile(r"\bPAGE(?:\s+NUMBER)?\s*:?\s+(\d+)\s+OF\s+(\d+)", re.IGNORECASE)


def check_pages(text: str, report: str) -> Iterator[Problem]:
    """Each page is numbered "i of n", over the whole report or starting again for each subject."""
    pages = text.split("\f")
    if not pages[-1].strip():
        pages.pop()
    number = total = 0
    for i, page in enumerate(pages, 1):
        found = PAGE_NUMBER.search(page)
        expected = (1, None) if number == total else (number + 1, total)
        if not found or int(found[1]) != expected[0] or expected[1] not in (None, int(found[2])):
            yield Problem("page numbers", f"{report} page {i}: missing, or out of order")
            return
        number, total = int(found[1]), int(found[2])
    if number != total:
        yield Problem("page numbers", f"{report}: ends at page {number} of {total}")


def pdf_text(path: Path) -> str:
    result = subprocess.run(
        ["pdftotext", "-layout", str(path), "-"], capture_output=True, check=True
    )
    return result.stdout.decode("utf-8", "replace")


def split_cells(rest: str) -> tuple[str | None, list[str] | None]:
    """A line's GPA and grade columns, after its number of grades."""
    if "***" in rest:
        return None, None
    cells = re.findall(r"\d\.\d{3}|\d{1,3}\.\d|\.|#\w+[!?]", rest)
    if len(cells) == len(GRADES) + 1:
        return (None if cells[0] == "." else cells[0]), cells[1:]
    return None, cells


def read_grade_lines(text: str, term: int) -> list[GradeLine]:
    patterns = SECTION_LINE_1032 if term == 1032 else SECTION_LINE
    out: list[GradeLine] = []
    for page, page_text in enumerate(text.split("\f"), 1):
        found = COLLEGE.search(page_text)
        college = found[1] if found else None
        subject: str | None = None
        dangling = ""  # a course number pdftotext put on a line of its own
        for line in page_text.split("\n"):
            # The tables by student level that follow repeat the totals.
            if "Summary by" in line:
                break
            if m := GRADE_SUBJECT.match(line):
                subject = m[1]
                continue
            if m := TOTAL_LINE.match(line):
                gpa, cells = split_cells(m["rest"])
                out.append(
                    GradeLine(m["kind"], page, college, subject, title=m["title"].strip(),
                              count=m["n"], gpa=gpa, cells=cells)
                )  # fmt: skip
                if m["kind"] == "Grand Total":
                    break
                continue
            m = patterns[0].match(line) or patterns[1].match(line)
            if m and subject:
                number, section = m["number"], m["section"]
                title_ends_in_number = m["title"] and line[m.end("title") : m.start("number")] == " "
                if " " in section and section[0] != "0" and (len(number) < 3 or title_ends_in_number):
                    number, section = section.split(" ", 1)
                gpa, cells = split_cells(m["rest"])
                out.append(
                    GradeLine("Section", page, college, subject, number, section,
                              m["title"].strip(), m["n"], gpa, cells)
                )  # fmt: skip
                continue
            stripped = line.strip()
            if re.fullmatch(r"\d{1,3}", stripped):
                dangling = stripped
                out.append(GradeLine("Unread", page, college, subject, title=stripped))
                continue
            # A one-digit course number on the line before, or run into the section.
            m = re.match(r"^(\d{3})(\d?)\s+(\d+)\s+\*\*\*", stripped)
            if m and subject and (dangling or m[2]):
                if dangling:
                    out.pop()
                out.append(
                    GradeLine("Section", page, college, subject, dangling or m[2], m[1], count=m[3])
                )
                dangling = ""
                continue
            dangling = ""
            # A row whose GPA dropped to the next line.
            if out and out[-1].cells == ["100.0"] and re.match(r"^\d\.\d{3}[\s.]+$", stripped):
                out[-1].gpa = stripped[:5]
                out[-1].cells = ["100.0"] + ["."] * (len(GRADES) - 1)
                continue
            if stripped:
                out.append(GradeLine("Unread", page, college, subject, title=stripped))
    return out


def printed_row(line: GradeLine, term: int) -> GradeRow:
    count = int(line.count)
    percents = gpa = None
    if count > MAX_REDACTED:
        percents = tuple(0.0 if c == "." else float(c) for c in line.cells or ())
        has_d = len(percents) == len(GRADES) and percents[GRADES.index("d")] > 0
        if line.gpa and "#" not in line.gpa and not (term == D_AS_C_TERM and has_d):
            gpa = float(line.gpa)
    return GradeRow(line.page, line.college or "", line.subject or "", int(line.number),
                    line.section.split(" ")[0], count, gpa, percents)  # fmt: skip


def table_rows(path: Path) -> list[GradeRow]:
    rows = []
    with path.open(newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            redacted = r["redacted"] == "true"
            rows.append(
                GradeRow(
                    int(r["pdf_page"]), r["academic_group_code"], r["subject_code"],
                    int(r["course_number"]), r["section"], int(r["num_grades"]),
                    float(r["ave_gpa"]) if r["ave_gpa"] and not redacted else None,
                    None if redacted else tuple(float(r[f"{g}_pct"] or 0) for g in GRADES),
                )
            )  # fmt: skip
    return rows


def check_rows(lines: list[GradeLine], rows: list[GradeRow], term: int) -> Iterator[Problem]:
    # The college is left out: a page may print it in a place pdftotext moves. Totals check it.
    def key(r: GradeRow) -> tuple:
        return (r.page, r.subject, r.number, r.section, r.count, r.gpa, r.percents)

    printed = Counter(key(printed_row(x, term)) for x in lines if x.kind == "Section")
    held = Counter(map(key, rows))
    for where, extra in (("only in the PDF", printed - held), ("only in tables/", held - printed)):
        for page, subject, number, section, count, *_ in sorted(extra, key=str):
            yield Problem(
                "grade rows",
                f"{term} page {page}: {subject} {number} section {section} ({count} grades) "
                f"reads differently {where}",
            )


def check_totals(lines: list[GradeLine], rows: list[GradeRow], term: int) -> Iterator[Problem]:
    held: dict[tuple[str, tuple], list[GradeRow]] = defaultdict(list)
    for r in rows:
        held["Course Total", (r.subject, r.number)].append(r)
        held["Dept. Total", (r.college, r.subject)].append(r)
        held["College Total", (r.college,)].append(r)
    printed: dict[tuple[str, tuple], list[GradeLine]] = defaultdict(list)
    last: tuple = ()
    for x in lines:
        if x.kind == "Section":
            last = (x.subject, int(x.number))
        elif x.kind == "Course Total" and last:
            printed[x.kind, last].append(x)
        elif x.kind == "Dept. Total" and last:
            printed[x.kind, (x.college, x.subject or last[0])].append(x)
        elif x.kind == "College Total":
            printed[x.kind, (x.title,)].append(x)
    for kind, key in held:
        # A course with one section prints no Course Total.
        if kind != "Course Total" and (kind, key) not in printed:
            yield Problem("printed totals", f"{term}: no {kind} printed for {' '.join(key)}")
    for (kind, key), totals in printed.items():
        name = f"{term} page {totals[0].page}: {kind} of {' '.join(map(str, key))}"
        sections = held.get((kind, key), [])
        total, filed = sum(int(t.count) for t in totals), sum(s.count for s in sections)
        if total != filed:
            yield Problem("printed totals", f"{name} prints {total} grades, its rows have {filed}")
            continue
        cells = totals[0].cells
        if len(totals) > 1 or not cells or len(cells) != len(GRADES) or any("#" in c for c in cells):
            continue  # the PDF prints no readable columns for this total
        visible = [s for s in sections if s.percents]
        seen = sum(s.count for s in visible)
        rounding = 0.0501 * (1 + seen / total)
        for i, cell in enumerate(cells):
            percent = 0.0 if cell == "." else float(cell)
            low = sum(s.percents[i] * s.count for s in visible if s.percents) / total
            if not low - rounding <= percent <= low + 100 * (total - seen) / total + rounding:
                yield Problem("printed totals", f"{name}: {GRADES[i].upper()} doesn't fit its rows")
                break


def check_unread(lines: list[GradeLine], text: str, term: int) -> Iterator[Problem]:
    for x in lines:
        if x.kind == "Unread" and re.search(r"\d", x.title) and not FURNITURE.match(x.title):
            yield Problem("unread lines", f"{term} grades page {x.page}: couldn't read a line")
    allowed = HEADINGS_BY_TERM.get(term, (HEADING,))
    headings = {" ".join(m[0].split()) for m in COLUMNS.finditer(text)}
    for heading in sorted(headings - set(allowed)):
        yield Problem("column headings", f"{term}: unexpected grade columns {heading[:80]!r}")
    if not headings:
        yield Problem("column headings", f"{term}: no grade columns found")


def compare_grades(text: str, rows: list[GradeRow], term: int) -> tuple[int, list[Problem]]:
    """How many printed rows were read, and every problem."""
    lines = read_grade_lines(text, term)
    read = sum(x.kind == "Section" for x in lines)
    if not read or not rows:
        return read, [Problem("grade rows", f"{term}: {read} rows in the PDF, {len(rows)} in tables/")]
    return read, [
        *check_rows(lines, rows, term),
        *check_totals(lines, rows, term),
        *check_unread(lines, text, term),
        *check_pages(text, f"{term} grades"),
    ]


SCHEDULE_SUBJECT = re.compile(r"(?:SUBJECT|Subject)\b.*?\(\s*(\d{3})\s*\)")
# Spring 2012 and reports like it print the section before the component.
SCHEDULE_LINES = tuple(
    re.compile(r"^\s*(?:[A-Z0-9]{1,3}\s+)?(?P<number>\d{1,3})\s+" + middle + r"\b(?P<rest>.*)$")
    for middle in (
        r"(?P<component>[A-Z]{3})\s+(?P<section>[0-9A-Z]{1,4})",
        r"(?P<section>[0-9A-Z]{1,4})\s+(?P<component>[A-Z]{3})",
    )
)


# Lines with numbers that are not rows: page headings and footings, and a subject's name and code.
SCHEDULE_FURNITURE = re.compile(
    r"^(?:Term|TERM)\s*:?\s+\d{4}\b|DEPARTMENT INSTRUCTIONAL REPORT|Office of the Registrar|"
    r"University of Wisconsin|\bR(?:un|UN) (?:Date|DATE|TIME)|^[A-Z][^\d]*\(\d{3}\)$"
)


@dataclass
class Schedule:
    rows: set[ScheduleRow]
    names: dict[str, set[str]]  # each instructor's printed names
    unread_pages: list[int]


def read_schedule(text: str) -> Schedule:
    out = Schedule(set(), defaultdict(set), [])
    subject: str | None = None
    for page, page_text in enumerate(text.split("\f"), 1):
        for line in page_text.split("\n"):
            if m := SCHEDULE_SUBJECT.search(line):
                subject = m[1]
                continue
            m = SCHEDULE_LINES[0].match(line) or SCHEDULE_LINES[1].match(line)
            taught = m and re.search(r"(?:^|\s)(\d{1,4})\s+(\d{10})\b(.*)$", m["rest"])
            total = taught or (m and re.search(r"\s(\d{1,4})(?:\s+\D*)?$", m["rest"]))
            if not m or not total:
                furniture = SCHEDULE_FURNITURE.search(line.strip()) or PAGE_NUMBER.search(line)
                if re.search(r"\d", line) and not furniture:
                    out.unread_pages.append(page)
                continue
            times = tuple(t.zfill(5) for t in re.findall(r"\b\d{1,2}:\d\d\b", m["rest"]))
            out.rows.add(
                ScheduleRow(page, subject, int(m["number"]), m["component"], m["section"], times,
                            int(total[1]), taught[2] if taught else "")
            )  # fmt: skip
            if taught:
                name = " ".join(re.sub(r"^\s*[A-Z]{1,2}\s*/", "", taught[3]).split())
                # A long name wraps to other lines, without numbers.
                if name:
                    out.names[taught[2]].add(name)
    return out


def clean_schedule(path: Path) -> Schedule:
    out = Schedule(set(), defaultdict(set), [])
    with path.open(newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            page = re.search(r"\(page (\d+)\)", r["source"])
            out.rows.add(
                ScheduleRow(int(page[1]) if page else 0, r["subject_code"], int(r["course_number"]),
                            r["component"], r["section"],
                            tuple(r[k] for k in ("start_time", "end_time") if r[k]),
                            int(r["total_enrollment"] or 0), r["instructor_id"])
            )  # fmt: skip
            out.names[r["instructor_id"]].add(" ".join(r["instructor_name"].split()))
    return out


def compare_schedule(text: str, held: Schedule, term: int) -> tuple[int, list[Problem]]:
    """How many printed rows were read, and every problem."""
    printed = read_schedule(text)
    if not printed.rows or not held.rows:
        return len(printed.rows), [
            Problem(
                "schedule rows",
                f"{term}: {len(printed.rows)} rows in the PDF, {len(held.rows)} in clean/",
            )
        ]
    problems = list(check_pages(text, f"{term} schedule"))
    problems += [
        Problem("unread lines", f"{term} schedule page {page}: couldn't read a line")
        for page in printed.unread_pages
    ]

    only_printed, only_held = printed.rows - held.rows, held.rows - printed.rows
    removed = {r for r in only_printed if r.instructor and replace(r, instructor="") in only_held}
    if len(removed) == INSTRUCTORS_REMOVED.get(term, 0):
        only_printed -= removed
        only_held -= {replace(r, instructor="") for r in removed}
    for where, extra in (("only in the PDF", only_printed), ("only in clean/", only_held)):
        for r in sorted({replace(r, instructor="") for r in extra}, key=str):
            problems.append(
                Problem(
                    "schedule rows",
                    f"{term} page {r.page}: {r.subject} {r.number} {r.component} {r.section} "
                    f"(its times, students or instructor) reads differently {where}",
                )
            )
    shared = printed.names.keys() & held.names.keys()
    renamed = sum(not printed.names[i] <= held.names[i] for i in shared)
    if renamed > MAX_NAMES_CORRECTED:
        problems.append(
            Problem("instructor names", f"{term}: {renamed:,} instructors' names read differently")
        )
    return len(printed.rows), problems


@dataclass(frozen=True)
class Report:
    kind: str
    term: int
    rows: int
    problems: tuple[Problem, ...]


CHANGED_REPORT = re.compile(
    r"^(?:raw/(?P<raw>\d+)-(?P<report>PDGR|DIR)\.csv|(?:clean|tables)/grades/(?P<grades>\d+)\.csv|"
    r"clean/dir/(?P<schedule>\d+)\.csv)$"
)


def changed_reports(paths: Iterable[str]) -> list[tuple[str, int]]:
    """The reports, as ("grades" or "schedule", term), whose data files are among `paths`."""
    found = set()
    for path in paths:
        if m := CHANGED_REPORT.match(path):
            grades = m["grades"] or m["report"] == "PDGR"
            found.add(("grades" if grades else "schedule", int(m["raw"] or m["grades"] or m["schedule"])))
    return sorted(found)


def every_report(repo: Path) -> list[tuple[str, int]]:
    grades = [("grades", int(p.stem)) for p in (repo / "tables/grades").glob("*.csv")]
    return sorted(grades + [("schedule", int(p.stem)) for p in (repo / "clean/dir").glob("*.csv")])


def missing_data(repo: Path, archive: Path) -> list[Problem]:
    """Reports in the archive with no data file. The extractor skipping one changes no file."""
    problems = []
    for folder, suffix, held in (("grades", "grades", "tables/grades"), ("dir", "dir", "clean/dir")):
        terms = [p.name.removesuffix(f"-{suffix}.pdf") for p in (archive / folder).glob("*.pdf")]
        if not terms:
            problems.append(Problem("missing data", f"no PDFs in the archive's {folder}/"))
        for term in sorted(terms):
            if not (repo / held / f"{term}.csv").is_file():
                problems.append(Problem("missing data", f"{folder}/{term}-{suffix}.pdf has no {held}/{term}.csv"))
    return problems


def check_report(repo: Path, archive: Path, kind: str, term: int) -> Report:
    if kind == "grades":
        pdf, data = archive / f"grades/{term}-grades.pdf", repo / f"tables/grades/{term}.csv"
    else:
        pdf, data = archive / f"dir/{term}-dir.pdf", repo / f"clean/dir/{term}.csv"
    missing = [p.name for p in (pdf, data) if not p.is_file()]
    if missing:
        return Report(kind, term, 0, (Problem(f"{kind} rows", f"{term}: no {' or '.join(missing)}"),))
    if kind == "grades":
        rows, problems = compare_grades(pdf_text(pdf), table_rows(data), term)
    else:
        rows, problems = compare_schedule(pdf_text(pdf), clean_schedule(data), term)
    return Report(kind, term, rows, tuple(problems))


def render_markdown(reports: list[Report], missing: list[Problem]) -> str:
    problems = [*missing, *(p for r in reports for p in r.problems)]
    lines = [f"### Second reading of the registrar's PDFs: {'FAIL' if problems else 'PASS'}", ""]
    if reports:
        lines += ["| Report | Term | Rows read | Problems |", "| --- | --- | ---: | ---: |"]
        lines += [f"| {r.kind} | `{r.term}` | {r.rows:,} | {len(r.problems):,} |" for r in reports]
    else:
        lines.append("No term's grades or schedule changed, so no PDF was read.")
    if problems:
        lines += ["", *(f"- **{p.check}:** {p.message}" for p in problems[:MAX_EXAMPLES])]
        if len(problems) > MAX_EXAMPLES:
            lines.append(f"- ... and {len(problems) - MAX_EXAMPLES:,} more")
    return "\n".join([*lines, ""])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--pdf-archive", type=Path, required=True, help="madgrades-pdf-archive checkout")
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--base-ref", help="Read the terms whose data changed since this ref")
    which.add_argument("--terms", type=int, nargs="+", help="Read these terms")
    which.add_argument("--all-terms", action="store_true")
    parser.add_argument("--markdown-out", type=Path)
    args = parser.parse_args(argv)

    if args.base_ref:
        diff = subprocess.run(
            ["git", "-C", str(args.repo), "diff", "--name-only", "--no-renames", f"{args.base_ref}...HEAD"],
            capture_output=True, check=True, text=True,
        )  # fmt: skip
        wanted = changed_reports(diff.stdout.splitlines())
    else:
        wanted = [r for r in every_report(args.repo) if args.all_terms or r[1] in args.terms]
        if not wanted:
            parser.error("no reports for those terms")
    reports = []
    for kind, term in wanted:
        reports.append(check_report(args.repo, args.pdf_archive, kind, term))
        print(f"{kind} {term}: {reports[-1].rows:,} rows, {len(reports[-1].problems)} problems", flush=True)
    missing = missing_data(args.repo, args.pdf_archive)
    markdown = render_markdown(reports, missing)
    if args.markdown_out:
        args.markdown_out.write_text(markdown, encoding="utf-8")
    else:
        print(markdown)
    return int(bool(missing) or any(r.problems for r in reports))


if __name__ == "__main__":
    sys.exit(main())
