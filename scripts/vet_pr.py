#!/usr/bin/env python3
"""Automated PR vetting and data-quality scorecard for madgrades-course-data.

Zero external dependencies (Python 3 stdlib only). Inspects changed files vs a
base ref, enforces narrow data-only scope for auto-merge eligibility, runs
deterministic data-quality gates on changed/new terms, and emits a Markdown
scorecard and JSON summary.

A sections file that only gains columns is checked for what changed: every old
column must match the base row for row, and the new columns must be valid. When
that is the term's only change, its unchanged grades and DIR files' findings are
reported as pre-existing rather than gated.

A finding proven to be a correct reading of its source PDF is excused by a verified exception in
scripts/vet_verified.json, which names exactly one row and the exact value flagged in it, with the
PDF page and a quote. An exception that matches no row of the data fails vet, and the scorecard
counts every finding excused. The same file lists PDGR reports with a different layout, so row
counts compare like with like. See CONTRIBUTING.md.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import subprocess
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Iterable

GRADE_TYPES: tuple[str, ...] = (
    "a",
    "ab",
    "b",
    "bc",
    "c",
    "d",
    "f",
    "s",
    "u",
    "cr",
    "n",
    "p",
    "i",
    "nw",
    "nr",
    "other",
)

GPA_WEIGHTS: dict[str, float] = {
    "a": 4.0,
    "ab": 3.5,
    "b": 3.0,
    "bc": 2.5,
    "c": 2.0,
    "d": 1.0,
    "f": 0.0,
}

ALLOWED_DATA_PREFIXES: tuple[str, ...] = (
    "raw/",
    "clean/",
    "tables/",
    "kaggle/",
)
ALLOWED_EXACT_DATA_FILES: frozenset[str] = frozenset({"pdf-archive.rev"})

# Historical term 1032 (Fall 2002) has a known Registrar PDF bug where D was
# weighted as 2.0 instead of 1.0 in Ave GPA.
KNOWN_HISTORICAL_GPA_BUG_TERMS: frozenset[int] = frozenset({1032})

# Maximum allowed rates / thresholds.
MAX_PCT_SUM: float = 100.5
MAX_NONLAW_GPA_DELTA_RATE: float = 0.01  # 1.0%
GPA_DELTA_TOLERANCE: float = 0.05
MIN_JOIN_RATE: float = 0.96  # 96.0%
MAX_ROW_DROP_FRACTION: float = 0.15  # 15.0%
# Row counts compare like with like: a PDGR report has this layout (grades by lecture section)
# unless scripts/vet_verified.json lists another for its term.
DEFAULT_REPORT_LAYOUT = "lecture sections"

SUSPICIOUS_TEXT_RE = re.compile(
    r"(Course\s*Total|Dept\.?\s*Total|College\s*Total|University\s*Total|Grand\s*Total|"
    r"Summary\s*by|Please\s*note|Office\s*of\s*the\s*Registrar|Institutional\s*Reporting|"
    r"Page\s*\d+\s*of|Section\s*Total|#Num!|Percentage\s*Distribution|Department\s*Instructional|"
    r"Freshmen|Sophomore|Undergraduates|Starting\s*in\s*Spring)",
    re.IGNORECASE,
)

GENERIC_COURSE_NAME_RE = re.compile(
    r"(Indep|Directed|Special|Topics|Seminar|Thesis|Research|Practicum|Field|Intern|"
    r"Study|Reading|Honors|Colloquium|Workshop|Dissertat|Clinical|Clerkship|Rotation|"
    r"Lab|Tutorial)",
    re.IGNORECASE,
)

TERM_PATH_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^raw/(\d+)-(PDGR|DIR)\.csv$"),
    re.compile(r"^clean/(?:grades|dir)/(\d+)\.csv$"),
    re.compile(r"^tables/(?:grades|sections|offerings|meetings|teachings)/(\d+)\.csv$"),
)

SECTIONS_PATH_RE = re.compile(r"^tables/sections/(\d+)\.csv$")

# A section's key in tables/sections and clean/dir (the extractor's Tables.SECTIONS key).
SECTION_KEY: tuple[str, ...] = (
    "term_code",
    "subject_code",
    "course_number",
    "offer",
    "session",
    "component",
    "section",
)
# The raw DIR's columns for the same key, in the same order, by normalized header name (upper
# case, words joined by "_"): their headers vary by term. SUBJECT holds the code in parentheses,
# as in "AIR FORCE AEROSPACE STUDIES (102)". Reports with no OFFER column have a blank offer.
RAW_DIR_SECTION_KEY: tuple[tuple[str, ...], ...] = (
    ("TERM",),
    ("SUBJECT",),
    ("CAT", "CATEGORY"),
    ("OFFER",),
    ("SESS", "SESSION"),
    ("COMP", "COMPONENT"),
    ("SECT", "SECTION"),
)
RAW_DIR_OPTIONAL_KEY: frozenset[str] = frozenset({"OFFER"})
RAW_DIR_PAGE = "PDF_PAGE_NUMBER"
RAW_SUBJECT_CODE_RE = re.compile(r"\(\s*(\d+)\s*\)\s*$")

# Where a section's first DIR line is: its page in the DIR PDF, its line in raw/<term>-DIR.csv
# and its line in clean/dir/<term>.csv. A "line" is a CSV record number, 1-based with the header
# on line 1, as the extractor's `source` counts them; a record with a quoted newline spans two
# physical lines, so in some raw DIRs it differs from an editor's line number.
SECTION_SOURCE_COLUMNS: tuple[str, ...] = ("pdf_page", "raw_csv_line", "clean_csv_line")
SOURCE_RAW_LINE_RE = re.compile(r"^[^:]+:(\d+)(?:\s|$)")
SOURCE_PDF_PAGE_RE = re.compile(r"\(page\s+(\d+)\)")

GATE_COLUMNS = "Column count consistency"
GATE_PARITY = "Raw-to-clean row parity"
GATE_PCT_SUM = "Unredacted pct_sum <= 100.5%"
GATE_REDACTED = "Redacted rows have zero pcts"
GATE_LEAKED = "No leaked footnotes, headers, or bad glyphs"
GATE_GPA = "Non-LAW GPA delta rate <= 1.0%"
GATE_JOIN = "Grades-to-sections join rate >= 96.0%"
GATE_BLEED = "No cascadeUp title bleed"
GATE_BLANK_INSTRUCTOR = "No blank instructor names"
GATE_ROW_DROP = "No >15% row drop vs prior same-season term"
GATE_SECTIONS_OLD_COLUMNS = "Sections keep every old column row for row"
GATE_SECTIONS_NEW_COLUMNS = "New sections columns are valid"

SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
SCORECARD_MARKER = "<!-- madgrades-vet-pr-scorecard -->"


@dataclass(frozen=True)
class GateResult:
    name: str
    passed: bool
    summary: str
    details: tuple[str, ...] = ()


@dataclass(frozen=True)
class TermStats:
    term: int
    season: str
    pdgr_rows: int
    dir_rows: int
    prev_same_season_term: int | None
    prev_pdgr_rows: int | None
    prev_dir_rows: int | None
    pdgr_delta_pct: float | None
    dir_delta_pct: float | None
    total_grades: int
    unique_courses: int
    join_rate: float | None
    nonlaw_gpa_delta_rate: float | None
    # The terms each report's rows are compared with. The PDGR one skips terms whose report has
    # a different layout (see find_previous_same_season_term).
    prev_pdgr_term: int | None = None
    prev_dir_term: int | None = None
    pdgr_layout: str = DEFAULT_REPORT_LAYOUT


@dataclass(frozen=True)
class SectionsColumnChange:
    """A tables/sections file that gained columns, compared with the base."""

    term: int
    added_columns: tuple[str, ...]
    rows: int
    # Count and first examples of old-column values that differ from the base, or a row count
    # change. Zero when every old column is identical row for row.
    old_column_problem_count: int
    old_column_problems: tuple[str, ...]
    # Count and first examples of new-column values that fail validation.
    new_column_problem_count: int
    new_column_problems: tuple[str, ...]
    # Blank values per new column, each allowed only where the cited clean line has no source.
    blanks: tuple[tuple[str, int], ...]
    dir_pdf_pages: int | None

    @property
    def old_columns_identical(self) -> bool:
        return self.old_column_problem_count == 0


@dataclass(frozen=True)
class VetReport:
    changed_files: tuple[str, ...]
    non_data_files: tuple[str, ...]
    narrow_scope_ok: bool
    all_gates_passed: bool
    auto_merge_eligible: bool
    changed_terms: tuple[int, ...]
    term_stats: tuple[TermStats, ...]
    total_grades_in_changed_terms: int
    subjects_count: int
    courses_count: int
    instructors_count: int
    gates: tuple[GateResult, ...]
    sections_column_changes: tuple[SectionsColumnChange, ...] = ()
    # Terms whose only change is new sections columns, with every old column identical.
    columns_only_terms: tuple[int, ...] = ()
    # Findings in those terms' unchanged grades and DIR files: reported, not gated.
    preexisting_findings: tuple[GateResult, ...] = ()
    # Findings each gate would have failed on, excused by a verified exception, by gate name.
    excused_counts: tuple[tuple[str, int], ...] = ()
    verified_exceptions: int = 0
    # PDGR reports whose layout isn't DEFAULT_REPORT_LAYOUT, by term.
    report_layouts: tuple[tuple[int, str], ...] = ()


# Verified exceptions: findings proven to be correct readings of the source PDFs. Each one names
# exactly one row and the exact value a gate flags in it, with the PDF evidence; see
# CONTRIBUTING.md. Missing, the file means no exceptions.
VERIFIED_PATH = "scripts/vet_verified.json"

CHECK_SUSPICIOUS = "suspicious text"
CHECK_CORRUPTED = "corrupted/newline"
CHECK_BLANK = "blank value"
CHECK_BLEED = "title bleed"
CHECK_BLANK_INSTRUCTOR = "blank instructor name"

# The gates a verified exception may excuse a finding of, by the name the file uses.
VERIFIED_GATES: dict[str, str] = {
    "leaked_text": GATE_LEAKED,
    "title_bleed": GATE_BLEED,
    "blank_instructor": GATE_BLANK_INSTRUCTOR,
}
# The checks each gate's exceptions may name.
GATE_CHECKS: dict[str, frozenset[str]] = {
    "leaked_text": frozenset({CHECK_SUSPICIOUS, CHECK_CORRUPTED, CHECK_BLANK}),
    "title_bleed": frozenset({CHECK_BLEED}),
    "blank_instructor": frozenset({CHECK_BLANK_INSTRUCTOR}),
}
# Title bleed compares a term's titles with those of every term not vetted in the same run, so
# whether a row is flagged depends on which terms a pull request changes. Its exceptions must
# still name a row in the data, but may excuse nothing in a run. The other gates read only the
# row, so an exception for them that excuses no finding in a vetted term is stale.
CONTEXT_DEPENDENT_GATES: frozenset[str] = frozenset({GATE_BLEED})

VERIFIED_EXCEPTION_FIELDS: frozenset[str] = frozenset(
    {
        "gate",
        "check",
        "term",
        "report",
        "page",
        "subject_code",
        "course_number",
        "component",
        "section",
        "field",
        "value",
        "instructor_id",
        "next_course_number",
        "evidence",
    }
)
VERIFIED_OPTIONAL_FIELDS: frozenset[str] = frozenset(
    {"component", "instructor_id", "next_course_number"}
)
EVIDENCE_FIELDS: frozenset[str] = frozenset({"pdf", "archive_rev", "quote"})
REPORT_LAYOUT_FIELDS: frozenset[str] = frozenset(
    {"term", "report", "layout", "page", "evidence"}
)
ARCHIVE_REV_RE = re.compile(r"^[0-9a-f]{7,40}$")

GATE_VERIFIED = "Verified exceptions match the data"


@dataclass(frozen=True)
class FindingKey:
    """Everything that identifies one flagged value in one row of a clean file."""

    gate: str
    check: str
    term: int
    report: str  # "PDGR" (clean/grades) or "DIR" (clean/dir)
    page: int | None
    subject_code: str
    course_number: str
    component: str  # DIR only
    section: str
    field: str
    value: str
    instructor_id: str  # DIR only
    next_course_number: str  # title bleed only


@dataclass(frozen=True)
class Finding:
    message: str
    # Set for the findings a verified exception may excuse.
    key: FindingKey | None = None


@dataclass(frozen=True)
class VerifiedException:
    key: FindingKey
    pdf: str
    archive_rev: str
    quote: str


@dataclass(frozen=True)
class ReportLayout:
    term: int
    report: str
    layout: str


@dataclass(frozen=True)
class VerifiedData:
    exceptions: tuple[VerifiedException, ...]
    layouts: dict[tuple[int, str], str]
    # Entries that don't parse: each fails the verified-exceptions gate.
    problems: tuple[str, ...]


def source_page(source: str) -> int | None:
    m = SOURCE_PDF_PAGE_RE.search(source)
    return int(m.group(1)) if m else None


def grades_key(
    gate: str,
    term: int,
    row: dict[str, str],
    check: str,
    field: str,
    next_course_number: str = "",
) -> FindingKey:
    return FindingKey(
        gate=gate,
        check=check,
        term=term,
        report="PDGR",
        page=source_page(row.get("source", "")),
        subject_code=row.get("subject_code", ""),
        course_number=row.get("course_number", ""),
        component="",
        section=row.get("section", ""),
        field=field,
        value=row.get(field, ""),
        instructor_id="",
        next_course_number=next_course_number,
    )


def dir_key(gate: str, term: int, row: dict[str, str], check: str, field: str) -> FindingKey:
    return FindingKey(
        gate=gate,
        check=check,
        term=term,
        report="DIR",
        page=source_page(row.get("source", "")),
        subject_code=row.get("subject_code", ""),
        course_number=row.get("course_number", ""),
        component=row.get("component", ""),
        section=row.get("section", ""),
        field=field,
        value=row.get(field, ""),
        instructor_id=row.get("instructor_id", "").strip(),
        next_course_number="",
    )


def parse_evidence(where: str, entry: dict, problems: list[str]) -> dict[str, str] | None:
    evidence = entry.get("evidence")
    if not isinstance(evidence, dict) or set(evidence) != EVIDENCE_FIELDS:
        problems.append(f"{where}: evidence must have exactly {sorted(EVIDENCE_FIELDS)}")
        return None
    if not all(isinstance(evidence[k], str) and evidence[k].strip() for k in EVIDENCE_FIELDS):
        problems.append(f"{where}: every evidence field must be non-empty text")
        return None
    if not ARCHIVE_REV_RE.match(evidence["archive_rev"]):
        problems.append(f"{where}: archive_rev {evidence['archive_rev']!r} is not a commit")
        return None
    return evidence


def parse_verified_exception(where: str, entry: object, problems: list[str]):
    if not isinstance(entry, dict):
        problems.append(f"{where}: not an object")
        return None
    unknown = set(entry) - VERIFIED_EXCEPTION_FIELDS
    missing = VERIFIED_EXCEPTION_FIELDS - VERIFIED_OPTIONAL_FIELDS - set(entry)
    if unknown or missing:
        problems.append(f"{where}: unknown fields {sorted(unknown)}, missing {sorted(missing)}")
        return None
    gate = VERIFIED_GATES.get(entry["gate"])
    if gate is None:
        problems.append(f"{where}: gate {entry['gate']!r} is not one of {sorted(VERIFIED_GATES)}")
        return None
    if entry["check"] not in GATE_CHECKS[entry["gate"]]:
        problems.append(f"{where}: check {entry['check']!r} is not one of {entry['gate']}'s")
        return None
    if entry["report"] not in ("PDGR", "DIR"):
        problems.append(f"{where}: report {entry['report']!r} is not PDGR or DIR")
        return None
    for name in ("term", "page"):
        if not isinstance(entry[name], int) or isinstance(entry[name], bool) or entry[name] < 1:
            problems.append(f"{where}: {name} {entry[name]!r} is not a positive integer")
            return None
    text_fields = VERIFIED_EXCEPTION_FIELDS - {"gate", "term", "page", "evidence"}
    if not all(isinstance(entry.get(k, ""), str) for k in text_fields):
        problems.append(f"{where}: every field but term, page and evidence must be text")
        return None
    if (gate == GATE_BLEED) != bool(entry.get("next_course_number")):
        problems.append(f"{where}: next_course_number is for title_bleed, which needs it")
        return None
    evidence = parse_evidence(where, entry, problems)
    if evidence is None:
        return None
    key = FindingKey(
        gate=gate,
        check=entry["check"],
        term=entry["term"],
        report=entry["report"],
        page=entry["page"],
        subject_code=entry["subject_code"],
        course_number=entry["course_number"],
        component=entry.get("component", ""),
        section=entry["section"],
        field=entry["field"],
        value=entry["value"],
        instructor_id=entry.get("instructor_id", ""),
        next_course_number=entry.get("next_course_number", ""),
    )
    return VerifiedException(key, evidence["pdf"], evidence["archive_rev"], evidence["quote"])


def parse_report_layout(where: str, entry: object, problems: list[str]) -> ReportLayout | None:
    if not isinstance(entry, dict) or set(entry) != REPORT_LAYOUT_FIELDS:
        problems.append(f"{where}: must have exactly {sorted(REPORT_LAYOUT_FIELDS)}")
        return None
    if entry["report"] != "PDGR":
        problems.append(f"{where}: only PDGR reports have layouts")
        return None
    for name in ("term", "page"):
        if not isinstance(entry[name], int) or isinstance(entry[name], bool) or entry[name] < 1:
            problems.append(f"{where}: {name} {entry[name]!r} is not a positive integer")
            return None
    if not isinstance(entry["layout"], str) or not entry["layout"].strip():
        problems.append(f"{where}: layout must be non-empty text")
        return None
    if entry["layout"] == DEFAULT_REPORT_LAYOUT:
        problems.append(f"{where}: {DEFAULT_REPORT_LAYOUT!r} is the default; don't list it")
        return None
    if parse_evidence(where, entry, problems) is None:
        return None
    return ReportLayout(entry["term"], entry["report"], entry["layout"])


def load_verified(path: Path) -> VerifiedData:
    """Reads the verified exceptions and report layouts. A missing file has neither."""
    if not path.is_file():
        return VerifiedData((), {}, ())
    problems: list[str] = []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        return VerifiedData((), {}, (f"{path.name}: {e}",))
    if (
        not isinstance(data, dict)
        or set(data) - {"exceptions", "report_layouts"}
        or not all(isinstance(data.get(k, []), list) for k in ("exceptions", "report_layouts"))
    ):
        return VerifiedData((), {}, (f"{path.name}: expected lists exceptions and report_layouts",))
    exceptions: list[VerifiedException] = []
    seen: set[FindingKey] = set()
    for i, entry in enumerate(data.get("exceptions", [])):
        exc = parse_verified_exception(f"{path.name} exceptions[{i}]", entry, problems)
        if exc is None:
            continue
        if exc.key in seen:
            problems.append(f"{path.name} exceptions[{i}]: duplicates an earlier exception")
            continue
        seen.add(exc.key)
        exceptions.append(exc)
    layouts: dict[tuple[int, str], str] = {}
    for i, entry in enumerate(data.get("report_layouts", [])):
        layout = parse_report_layout(f"{path.name} report_layouts[{i}]", entry, problems)
        if layout is None:
            continue
        if (layout.term, layout.report) in layouts:
            problems.append(f"{path.name} report_layouts[{i}]: term listed twice")
            continue
        layouts[(layout.term, layout.report)] = layout.layout
    return VerifiedData(tuple(exceptions), layouts, tuple(problems))


def value_trips_check(key: FindingKey) -> bool:
    """Whether the exception's value is one its check flags, so it can only excuse that."""
    if key.check == CHECK_SUSPICIOUS:
        return bool(SUSPICIOUS_TEXT_RE.search(key.value))
    if key.check == CHECK_CORRUPTED:
        return any(c in key.value for c in ("\ufffd", "¿", "\n", "\r"))
    if key.check == CHECK_BLANK:
        return key.field == "course_name" and not key.value.strip()
    if key.check == CHECK_BLANK_INSTRUCTOR:
        return key.field == "instructor_name" and not key.value.strip() and bool(key.instructor_id)
    return key.check == CHECK_BLEED and key.field == "course_name" and bool(key.value.strip())


def rows_matching_exception(repo: Path, key: FindingKey, cache: dict[Path, list]) -> int:
    """How many rows of the clean file have the exception's row and its exact value."""
    path = repo / "clean" / ("grades" if key.report == "PDGR" else "dir") / f"{key.term}.csv"
    if path not in cache:
        if not path.is_file():
            cache[path] = []
        else:
            with path.open(newline="", encoding="utf-8", errors="replace") as f:
                cache[path] = list(csv.DictReader(f))
    rows = cache[path]
    matches = 0
    for i, row in enumerate(rows):
        candidate = (
            grades_key(key.gate, key.term, row, key.check, key.field)
            if key.report == "PDGR"
            else dir_key(key.gate, key.term, row, key.check, key.field)
        )
        if key.field not in row or candidate != replace(key, next_course_number=""):
            continue
        if key.next_course_number:
            nxt = rows[i + 1] if i + 1 < len(rows) else {}
            if (
                nxt.get("subject_code") != key.subject_code
                or nxt.get("course_number") != key.next_course_number
                or nxt.get("course_name") != key.value
            ):
                continue
        matches += 1
    return matches


def excuse_verified(
    findings: dict[str, list[Finding]],
    exceptions: Iterable[VerifiedException],
    used: dict[FindingKey, int],
) -> tuple[dict[str, list[str]], dict[str, int]]:
    """Drops each finding a verified exception names; returns the rest and counts per gate.

    A finding is excused only when its key equals an exception's exactly, and only when no
    other finding has the same key, so one exception never excuses two rows.
    """
    by_key = {e.key: e for e in exceptions}
    key_counts: dict[FindingKey, int] = defaultdict(int)
    for gate_findings in findings.values():
        for f in gate_findings:
            if f.key is not None:
                key_counts[f.key] += 1
    kept: dict[str, list[str]] = defaultdict(list)
    excused: dict[str, int] = defaultdict(int)
    for gate, gate_findings in findings.items():
        for f in gate_findings:
            if f.key is not None and f.key in by_key:
                used[f.key] = key_counts[f.key]
                if key_counts[f.key] == 1:
                    excused[gate] += 1
                    continue
            kept[gate].append(f.message)
    return kept, dict(excused)


def check_verified(
    repo: Path,
    verified: VerifiedData,
    used: dict[FindingKey, int],
    vetted_terms: set[int],
) -> GateResult:
    """Fails on a malformed entry or a stale exception.

    Every exception must name exactly one row of the data with its exact value, in every run,
    whatever the pull request changes. In a vetted term, an exception for a gate that reads only
    the row must also excuse exactly one finding.
    """
    problems = list(verified.problems)
    cache: dict[Path, list] = {}
    for term, report in sorted(verified.layouts):
        if not (repo / "clean" / "grades" / f"{term}.csv").is_file():
            problems.append(f"report layout for {term} {report}: no clean/grades/{term}.csv")
    for exc in verified.exceptions:
        k = exc.key
        where = (
            f"exception {k.term} {k.report} page {k.page} {k.subject_code}-{k.course_number} "
            f"s={k.section} {k.field}={k.value!r}"
        )
        rows = rows_matching_exception(repo, k, cache)
        if not value_trips_check(k):
            problems.append(f"{where}: its check {k.check!r} doesn't flag this value")
        elif rows != 1:
            problems.append(f"{where}: stale, matches {rows} rows of the data, not 1")
        elif used.get(k, 0) > 1:
            problems.append(f"{where}: matches {used[k]} findings, not 1")
        elif (
            k.term in vetted_terms
            and k.gate not in CONTEXT_DEPENDENT_GATES
            and used.get(k, 0) != 1
        ):
            problems.append(f"{where}: stale, excuses no finding")
    excused = sum(1 for k, n in used.items() if n == 1)
    summary = (
        f"{len(verified.exceptions)} exceptions in {VERIFIED_PATH}, {excused} findings excused, "
        f"{len(verified.layouts)} report layouts; "
    )
    summary += f"{len(problems)} problems" if problems else "all current"
    return GateResult(
        name=GATE_VERIFIED,
        passed=not problems,
        summary=summary,
        details=tuple(problems[:MAX_PROBLEM_EXAMPLES]),
    )


def term_season(term: int) -> str:
    digit = term % 10
    return {2: "Fall", 4: "Spring", 6: "Summer"}.get(digit, f"Other({digit})")


def is_allowed_data_path(rel_path: str) -> bool:
    normalized = rel_path.lstrip("./")
    if normalized in ALLOWED_EXACT_DATA_FILES:
        return True
    return any(normalized.startswith(prefix) for prefix in ALLOWED_DATA_PREFIXES)


def check_narrow_scope(changed_files: Iterable[str]) -> tuple[bool, list[str]]:
    files = list(changed_files)
    non_data = [f for f in files if not is_allowed_data_path(f)]
    return (len(files) > 0 and len(non_data) == 0), non_data


def extract_changed_terms(changed_files: Iterable[str]) -> list[int]:
    terms: set[int] = set()
    for rel_path in changed_files:
        normalized = rel_path.lstrip("./")
        for pat in TERM_PATH_PATTERNS:
            m = pat.match(normalized)
            if m:
                terms.add(int(m.group(1)))
                break
    return sorted(terms)


def git_changed_files(repo: Path, base_ref: str, head_ref: str) -> list[str]:
    proc = subprocess.run(
        ["git", "-C", str(repo), "diff", "--name-only", "--no-renames", f"{base_ref}...{head_ref}"],
        capture_output=True,
        text=True,
        check=True,
    )
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def git_merge_base(repo: Path, base_ref: str, head_ref: str) -> str:
    """The commit the changed files are diffed from (`base...head`)."""
    proc = subprocess.run(
        ["git", "-C", str(repo), "merge-base", base_ref, head_ref],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def git_paths_unchanged(repo: Path, base: str, paths: list[str]) -> bool:
    """Whether the working tree has these paths exactly as `base` has them."""
    proc = subprocess.run(
        ["git", "-C", str(repo), "diff", "--quiet", "--no-renames", base, "--", *paths],
        capture_output=True,
        check=False,
    )
    return proc.returncode == 0


def term_data_paths(term: int) -> list[str]:
    """Every per-term file the term's checks read, except its sections file."""
    return [
        f"raw/{term}-PDGR.csv",
        f"raw/{term}-DIR.csv",
        f"clean/grades/{term}.csv",
        f"clean/dir/{term}.csv",
        *(f"tables/{t}/{term}.csv" for t in ("grades", "offerings", "meetings", "teachings")),
    ]


def git_show_file(repo: Path, ref: str, rel_path: str) -> str | None:
    proc = subprocess.run(
        ["git", "-C", str(repo), "show", f"{ref}:{rel_path}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    return proc.stdout


def count_csv_rows_and_mismatches(path: Path) -> tuple[int, list[str]]:
    mismatches: list[str] = []
    if not path.exists():
        return 0, mismatches
    with path.open(newline="", encoding="utf-8", errors="replace") as f:
        reader = csv.reader(f)
        header = next(reader, None)
        if not header:
            return 0, [f"{path.name}: empty file"]
        ncols = len(header)
        nrows = 0
        for lineno, row in enumerate(reader, start=2):
            nrows += 1
            if len(row) != ncols:
                mismatches.append(f"{path.name}:{lineno} has {len(row)} cols, expected {ncols}")
    return nrows, mismatches


def load_all_term_row_counts(repo: Path) -> tuple[dict[int, int], dict[int, int]]:
    pdgr_counts: dict[int, int] = {}
    dir_counts: dict[int, int] = {}
    grades_dir = repo / "clean" / "grades"
    if grades_dir.is_dir():
        for path in sorted(grades_dir.glob("*.csv")):
            if path.stem.isdigit():
                with path.open(newline="", encoding="utf-8", errors="replace") as f:
                    pdgr_counts[int(path.stem)] = max(0, sum(1 for _ in f) - 1)
    dir_dir = repo / "clean" / "dir"
    if dir_dir.is_dir():
        for path in sorted(dir_dir.glob("*.csv")):
            if path.stem.isdigit():
                with path.open(newline="", encoding="utf-8", errors="replace") as f:
                    dir_counts[int(path.stem)] = max(0, sum(1 for _ in f) - 1)
    return pdgr_counts, dir_counts


def find_previous_same_season_term(
    term: int,
    term_counts: dict[int, int],
    layouts: dict[int, str] | None = None,
) -> tuple[int | None, int | None]:
    """The nearest earlier term of the same season with rows, and its row count.

    With `layouts` (a report layout per term, DEFAULT_REPORT_LAYOUT when not listed), it is the
    nearest such term whose report has the same layout, so row counts compare like with like.
    When no earlier term has the same layout, it is the nearest earlier term of the season.
    """
    season = term_season(term)
    candidates = [
        t for t in term_counts if t < term and term_season(t) == season and term_counts[t] > 0
    ]
    if layouts is not None:
        layout = layouts.get(term, DEFAULT_REPORT_LAYOUT)
        same = [t for t in candidates if layouts.get(t, DEFAULT_REPORT_LAYOUT) == layout]
        candidates = same or candidates
    if not candidates:
        return None, None
    prev = max(candidates)
    return prev, term_counts[prev]


def load_historical_course_titles(
    repo: Path, exclude_terms: set[int]
) -> dict[tuple[str, str], set[str]]:
    titles: dict[tuple[str, str], set[str]] = defaultdict(set)
    grades_dir = repo / "clean" / "grades"
    if not grades_dir.is_dir():
        return titles
    for path in sorted(grades_dir.glob("*.csv")):
        if not path.stem.isdigit():
            continue
        term = int(path.stem)
        if term in exclude_terms:
            continue
        with path.open(newline="", encoding="utf-8", errors="replace") as f:
            reader = csv.DictReader(f)
            for row in reader:
                cname = row.get("course_name", "").strip()
                if cname:
                    titles[(row.get("subject_code", ""), row.get("course_number", ""))].add(cname)
    return titles


def count_corpus_entities(repo: Path) -> tuple[int, int, int]:
    subjects_count = 0
    subj_path = repo / "tables" / "subjects.csv"
    if subj_path.is_file():
        with subj_path.open(newline="", encoding="utf-8", errors="replace") as f:
            subjects_count = sum(1 for _ in csv.DictReader(f))

    instructors_count = 0
    inst_path = repo / "tables" / "instructors.csv"
    if inst_path.is_file():
        with inst_path.open(newline="", encoding="utf-8", errors="replace") as f:
            instructors_count = sum(1 for _ in csv.DictReader(f))

    courses: set[tuple[str, str]] = set()
    grades_dir = repo / "clean" / "grades"
    if grades_dir.is_dir():
        for path in sorted(grades_dir.glob("*.csv")):
            if not path.stem.isdigit():
                continue
            with path.open(newline="", encoding="utf-8", errors="replace") as f:
                for row in csv.DictReader(f):
                    courses.add((row.get("subject_code", ""), row.get("course_number", "")))
    return subjects_count, len(courses), instructors_count


def load_blank_instructor_ids(text: str) -> set[str]:
    blanks: set[str] = set()
    reader = csv.DictReader(text.splitlines())
    for row in reader:
        iid = row.get("instructor_id", "").strip()
        name = row.get("name", "").strip()
        if not name:
            blanks.add(iid or "<empty-id>")
    return blanks


MAX_PROBLEM_EXAMPLES = 10


class ProblemLog:
    """Counts problems and keeps the first few as examples."""

    def __init__(self) -> None:
        self.count = 0
        self.examples: list[str] = []

    def add(self, problem: str) -> None:
        self.count += 1
        if len(self.examples) < MAX_PROBLEM_EXAMPLES:
            self.examples.append(problem)


def read_csv_text(text: str) -> tuple[list[str], list[list[str]]]:
    """Header and records. Record i (0-based) is on line i + 2, the header on line 1."""
    reader = csv.reader(io.StringIO(text, newline=""))
    header = next(reader, [])
    return header, list(reader)


def read_csv_file(path: Path) -> tuple[list[str], list[list[str]]] | None:
    if not path.is_file():
        return None
    return read_csv_text(path.read_text(encoding="utf-8", errors="replace"))


def parse_positive_int(value: str) -> int | None:
    if not value.isascii() or not value.isdigit():
        return None
    number = int(value)
    return number if number > 0 else None


def dir_pdf_page_count(dir_pdfs: Path | None, term: int) -> int | None:
    """The term's DIR PDF page count, when its PDF is given and pdfinfo can read it."""
    if dir_pdfs is None:
        return None
    pdf = dir_pdfs / f"{term}-dir.pdf"
    if not pdf.is_file():
        return None
    try:
        proc = subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    m = re.search(r"^Pages:\s+(\d+)\s*$", proc.stdout, re.MULTILINE)
    return int(m.group(1)) if m else None


def compare_old_columns(
    term: int,
    base: tuple[list[str], list[list[str]]],
    head: tuple[list[str], list[list[str]]],
) -> ProblemLog:
    """Every base column must keep the same value in the same row of head."""
    problems = ProblemLog()
    base_header, base_rows = base
    head_header, head_rows = head
    if len(base_rows) != len(head_rows):
        problems.add(f"term {term}: {len(base_rows):,} rows on the base, {len(head_rows):,} now")
    head_index = {name: i for i, name in enumerate(head_header)}
    for i, (base_row, head_row) in enumerate(zip(base_rows, head_rows, strict=False)):
        for base_col, name in enumerate(base_header):
            old = base_row[base_col] if base_col < len(base_row) else None
            head_col = head_index[name]
            new = head_row[head_col] if head_col < len(head_row) else None
            if old != new:
                problems.add(f"term {term} line {i + 2} {name}: {old!r} became {new!r}")
    return problems


def normalize_header(name: str) -> str:
    return "_".join(re.findall(r"[A-Z0-9]+", name.upper()))


def raw_dir_columns(header: list[str]) -> tuple[list[int | None], int | None]:
    """Where the raw DIR keeps each section key column and the PDF page, by header name."""
    index = {normalize_header(name): i for i, name in enumerate(header)}
    key_cols = [
        next((index[a] for a in aliases if a in index), None) for aliases in RAW_DIR_SECTION_KEY
    ]
    return key_cols, index.get(RAW_DIR_PAGE)


def raw_dir_section_key(key_cols: list[int | None], record: list[str]) -> tuple[str, ...] | None:
    values: list[str] = []
    for aliases, col in zip(RAW_DIR_SECTION_KEY, key_cols, strict=True):
        if col is None:
            if aliases[0] not in RAW_DIR_OPTIONAL_KEY:
                return None
            values.append("")
        elif col >= len(record):
            return None
        else:
            values.append(record[col].strip())
    m = RAW_SUBJECT_CODE_RE.search(values[1])
    values[1] = m.group(1) if m else values[1]
    return tuple(values)


def validate_section_sources(
    term: int,
    head: tuple[list[str], list[list[str]]],
    added_columns: tuple[str, ...],
    raw_dir: tuple[list[str], list[list[str]]] | None,
    clean_dir: tuple[list[str], list[list[str]]] | None,
    page_count: int | None,
) -> tuple[ProblemLog, dict[str, int]]:
    """Checks pdf_page, raw_csv_line and clean_csv_line cite the section's first DIR line.

    clean_csv_line must name the section's first line in clean/dir/<term>.csv. raw_csv_line and
    pdf_page must match that line's `source` and the raw line it names, which must be the same
    section; either may be blank only where that source has none. pdf_page must also be within
    the DIR PDF's pages when the page count is known.
    """
    problems = ProblemLog()
    blanks = {name: 0 for name in added_columns if name in SECTION_SOURCE_COLUMNS}
    for name in added_columns:
        if name not in SECTION_SOURCE_COLUMNS:
            problems.add(f"term {term}: no check for the new column {name!r}")

    header, rows = head
    index = {name: i for i, name in enumerate(header)}
    if any(name not in index for name in SECTION_KEY):
        problems.add(f"term {term}: sections has no {', '.join(SECTION_KEY)} columns")
        return problems, blanks

    clean_header, clean_rows = clean_dir if clean_dir is not None else ([], [])
    clean_index = {name: i for i, name in enumerate(clean_header)}
    clean_keys: list[tuple[str, ...] | None] = []
    first_clean_line: dict[tuple[str, ...], int] = {}
    for i, record in enumerate(clean_rows):
        if all(name in clean_index and clean_index[name] < len(record) for name in SECTION_KEY):
            key = tuple(record[clean_index[name]] for name in SECTION_KEY)
            first_clean_line.setdefault(key, i + 2)
            clean_keys.append(key)
        else:
            clean_keys.append(None)
    raw_header, raw_rows = raw_dir if raw_dir is not None else ([], [])
    raw_key_cols, raw_page_col = raw_dir_columns(raw_header)
    if raw_dir is not None and raw_page_col is None:
        problems.add(f"term {term}: raw/{term}-DIR.csv has no {RAW_DIR_PAGE} column")

    def cell(row: list[str], name: str) -> str | None:
        if name not in index:
            return None
        return row[index[name]].strip() if index[name] < len(row) else ""

    for i, row in enumerate(rows):
        where = f"term {term} sections line {i + 2}"
        key = tuple(row[index[name]] if index[name] < len(row) else "" for name in SECTION_KEY)

        # The clean line, and the raw line and page its source names.
        source_raw_line: int | None = None
        source_page: int | None = None
        clean_value = cell(row, "clean_csv_line")
        if clean_value is not None:
            clean_line = parse_positive_int(clean_value)
            if clean_value == "":
                if "clean_csv_line" in blanks:
                    blanks["clean_csv_line"] += 1
                problems.add(f"{where}: blank clean_csv_line, but every section has a clean line")
            elif clean_line is None:
                problems.add(f"{where}: clean_csv_line {clean_value!r} is not a positive integer")
            elif clean_dir is None:
                problems.add(
                    f"{where}: clean_csv_line {clean_line}, but clean/dir/{term}.csv is missing"
                )
            elif clean_line - 2 >= len(clean_rows) or clean_line < 2:
                problems.add(
                    f"{where}: clean_csv_line {clean_line} is past clean/dir/{term}.csv's "
                    f"{len(clean_rows) + 1} lines"
                )
            elif clean_keys[clean_line - 2] != key:
                problems.add(
                    f"{where}: clean_csv_line {clean_line} is section "
                    f"{clean_keys[clean_line - 2]}, not {key}"
                )
            else:
                if first_clean_line[key] != clean_line:
                    problems.add(
                        f"{where}: clean_csv_line {clean_line} is not the section's first line "
                        f"({first_clean_line[key]})"
                    )
                record = clean_rows[clean_line - 2]
                source_col = clean_index.get("source")
                source = (
                    record[source_col]
                    if source_col is not None and source_col < len(record)
                    else ""
                )
                m = SOURCE_RAW_LINE_RE.search(source)
                source_raw_line = int(m.group(1)) if m else None
                m = SOURCE_PDF_PAGE_RE.search(source)
                source_page = int(m.group(1)) if m else None

        raw_page: str | None = None
        raw_value = cell(row, "raw_csv_line") if "raw_csv_line" in blanks else None
        if raw_value is not None:
            raw_line = parse_positive_int(raw_value)
            if raw_value == "":
                blanks["raw_csv_line"] += 1
                if source_raw_line is not None:
                    problems.add(
                        f"{where}: blank raw_csv_line, but its clean line cites raw line "
                        f"{source_raw_line}"
                    )
            elif raw_line is None:
                problems.add(f"{where}: raw_csv_line {raw_value!r} is not a positive integer")
            elif raw_dir is None:
                problems.add(f"{where}: raw_csv_line {raw_line}, but raw/{term}-DIR.csv is missing")
            elif raw_line < 2 or raw_line - 2 >= len(raw_rows):
                problems.add(
                    f"{where}: raw_csv_line {raw_line} is past raw/{term}-DIR.csv's "
                    f"{len(raw_rows) + 1} lines"
                )
            else:
                record = raw_rows[raw_line - 2]
                raw_key = raw_dir_section_key(raw_key_cols, record)
                if raw_key != key:
                    problems.add(
                        f"{where}: raw_csv_line {raw_line} is section {raw_key}, not {key}"
                    )
                if source_raw_line is not None and source_raw_line != raw_line:
                    problems.add(
                        f"{where}: raw_csv_line {raw_line}, but its clean line cites raw line "
                        f"{source_raw_line}"
                    )
                if raw_page_col is not None and raw_page_col < len(record):
                    raw_page = record[raw_page_col].strip()

        page_value = cell(row, "pdf_page") if "pdf_page" in blanks else None
        if page_value is not None:
            page = parse_positive_int(page_value)
            if page_value == "":
                blanks["pdf_page"] += 1
                if source_page is not None or raw_page:
                    problems.add(
                        f"{where}: blank pdf_page, but its clean line cites page "
                        f"{source_page} and its raw line is on page {raw_page!r}"
                    )
            elif page is None:
                problems.add(f"{where}: pdf_page {page_value!r} is not a positive integer")
            else:
                if source_page is None and raw_page is None:
                    problems.add(f"{where}: pdf_page {page}, but no clean or raw line gives a page")
                if page_count is not None and page > page_count:
                    problems.add(
                        f"{where}: pdf_page {page} is past the DIR PDF's {page_count} pages"
                    )
                if source_page is not None and source_page != page:
                    problems.add(
                        f"{where}: pdf_page {page}, but its clean line cites page {source_page}"
                    )
                if raw_page is not None and raw_page != str(page):
                    problems.add(
                        f"{where}: pdf_page {page}, but its raw line is on page {raw_page!r}"
                    )

    return problems, blanks


def check_sections_column_changes(
    repo: Path,
    changed_files: Iterable[str],
    base_commit: str,
    dir_pdfs: Path | None = None,
) -> list[SectionsColumnChange]:
    """Compares each changed sections file that gained columns with the merge base."""
    changes: list[SectionsColumnChange] = []
    for rel_path in sorted(changed_files):
        m = SECTIONS_PATH_RE.match(rel_path.lstrip("./"))
        if not m:
            continue
        term = int(m.group(1))
        base_text = git_show_file(repo, base_commit, rel_path)
        head = read_csv_file(repo / rel_path)
        if base_text is None or head is None:
            continue
        base = read_csv_text(base_text)
        # Gaining columns means the old header, unchanged, then new names. Anything else (a
        # reorder, a dropped or repeated column) is not an addition: the full checks cover it.
        if (
            len(head[0]) <= len(base[0])
            or head[0][: len(base[0])] != base[0]
            or len(set(head[0])) != len(head[0])
        ):
            continue
        added = tuple(head[0][len(base[0]) :])
        old = compare_old_columns(term, base, head)
        page_count = dir_pdf_page_count(dir_pdfs, term)
        new, blanks = validate_section_sources(
            term,
            head,
            added,
            read_csv_file(repo / "raw" / f"{term}-DIR.csv"),
            read_csv_file(repo / "clean" / "dir" / f"{term}.csv"),
            page_count,
        )
        changes.append(
            SectionsColumnChange(
                term=term,
                added_columns=added,
                rows=len(head[1]),
                old_column_problem_count=old.count,
                old_column_problems=tuple(old.examples),
                new_column_problem_count=new.count,
                new_column_problems=tuple(new.examples),
                blanks=tuple(blanks.items()),
                dir_pdf_pages=page_count,
            )
        )
    return changes


def columns_only_change_terms(
    repo: Path,
    changed_files: Iterable[str],
    changes: Iterable[SectionsColumnChange],
    base: str | None,
) -> set[int]:
    """Terms whose only change is a sections file that only gained columns.

    Each term's other files must be in no changed path and also match `base` exactly, so a
    rename or a change the file list misses still runs the term's full checks.
    """
    files = list(changed_files)
    terms = {c.term for c in changes if c.old_columns_identical}
    for rel_path in files:
        normalized = rel_path.lstrip("./")
        if SECTIONS_PATH_RE.match(normalized):
            continue
        terms -= set(extract_changed_terms([normalized]))
    if base is None:
        return set()
    return {t for t in terms if git_paths_unchanged(repo, base, term_data_paths(t))}


def term_gates(
    findings: dict[str, list[str]], excused: dict[str, int] | None = None
) -> list[GateResult]:
    """The per-term gates, from each gate's findings and how many verified exceptions excused."""

    def gate(name: str, ok: str, bad: str) -> GateResult:
        found = findings.get(name, [])
        summary = ok if not found else bad.format(n=len(found), joined="; ".join(found))
        if excused and excused.get(name):
            summary += f" ({excused[name]:,} excused by verified exceptions)"
        return GateResult(
            name=name,
            passed=not found,
            summary=summary,
            details=tuple(found[:MAX_PROBLEM_EXAMPLES]),
        )

    return [
        gate(GATE_COLUMNS, "0 mismatches", "{n} mismatches"),
        gate(GATE_PARITY, "0 drops", "{n} mismatches"),
        gate(GATE_PCT_SUM, "0 violations", "{n} rows"),
        gate(GATE_REDACTED, "0 violations", "{n} rows"),
        gate(GATE_LEAKED, "0 violations", "{n} rows"),
        gate(GATE_GPA, "within threshold", "{joined}"),
        gate(GATE_JOIN, "within threshold", "{joined}"),
        gate(GATE_BLEED, "0 suspects", "{n} suspects"),
        gate(GATE_BLANK_INSTRUCTOR, "0 blank names", "{n} blank names"),
        gate(GATE_ROW_DROP, "within threshold", "{joined}"),
    ]


def sections_column_gates(changes: list[SectionsColumnChange]) -> list[GateResult]:
    """Gates for sections files that gained columns: none when no file did."""
    if not changes:
        return []
    changed_old = [c for c in changes if not c.old_columns_identical]
    old_details = [d for c in changed_old for d in c.old_column_problems]
    bad_new = [c for c in changes if c.new_column_problem_count]
    new_count = sum(c.new_column_problem_count for c in changes)
    new_details = [d for c in bad_new for d in c.new_column_problems]
    rows = sum(c.rows for c in changes)
    blanks: dict[str, int] = defaultdict(int)
    for c in changes:
        for name, n in c.blanks:
            blanks[name] += n
    blank_text = ", ".join(f"{name} {n:,}" for name, n in blanks.items()) or "none"
    paged = sum(1 for c in changes if c.dir_pdf_pages is not None)
    return [
        GateResult(
            name=GATE_SECTIONS_OLD_COLUMNS,
            passed=not changed_old,
            summary=(
                f"{len(changes)} files gained columns; every old column identical"
                if not changed_old
                else f"{len(changed_old)} of {len(changes)} files changed old columns "
                f"({sum(c.old_column_problem_count for c in changed_old):,} values)"
            ),
            details=tuple(old_details[:MAX_PROBLEM_EXAMPLES]),
        ),
        GateResult(
            name=GATE_SECTIONS_NEW_COLUMNS,
            passed=new_count == 0,
            summary=(
                f"{rows:,} rows checked, {new_count:,} problems in {len(bad_new)} files; "
                f"blanks where the source has none: {blank_text}; "
                f"DIR PDF page count known for {paged} of {len(changes)} terms"
            ),
            details=tuple(new_details[:MAX_PROBLEM_EXAMPLES]),
        ),
    ]


def vet_repository(
    repo: Path,
    changed_files: list[str],
    base_ref: str | None = None,
    all_terms: bool = False,
    dir_pdfs: Path | None = None,
    head_ref: str = "HEAD",
    verified_path: Path | None = None,
) -> VetReport:
    narrow_scope_ok, non_data_files = check_narrow_scope(changed_files)
    verified = load_verified(verified_path or repo / VERIFIED_PATH)
    pdgr_layouts = {
        t: layout for (t, report), layout in verified.layouts.items() if report == "PDGR"
    }
    all_pdgr_counts, all_dir_counts = load_all_term_row_counts(repo)

    if all_terms:
        target_terms = sorted(set(all_pdgr_counts) | set(all_dir_counts))
    else:
        target_terms = extract_changed_terms(changed_files)

    merge_base = git_merge_base(repo, base_ref, head_ref) if base_ref and not all_terms else None
    sections_changes = (
        check_sections_column_changes(repo, changed_files, merge_base, dir_pdfs)
        if merge_base
        else []
    )
    columns_only_terms = columns_only_change_terms(
        repo, changed_files, sections_changes, merge_base
    )

    # Per-term findings by gate. A term whose only change is new sections columns, with every old
    # column identical, keeps its grades and DIR files as they are on the base, so its findings go
    # to `preexisting`: reported as pre-existing and unchanged, not gated.
    gating: dict[str, list[Finding]] = defaultdict(list)
    preexisting: dict[str, list[Finding]] = defaultdict(list)
    pin_violations: list[str] = []

    # Check pdf-archive.rev validity if modified
    if "pdf-archive.rev" in changed_files:
        rev_path = repo / "pdf-archive.rev"
        if not rev_path.is_file():
            pin_violations.append("pdf-archive.rev is missing")
        else:
            rev = rev_path.read_text(encoding="utf-8").strip()
            if not SHA40_RE.match(rev):
                pin_violations.append(f"pdf-archive.rev is not a 40-char hex SHA: {rev!r}")

    # Load historical course titles once if there are terms with grades to check
    terms_with_grades = [
        t for t in target_terms if (repo / "clean" / "grades" / f"{t}.csv").is_file()
    ]
    historical_titles = (
        load_historical_course_titles(repo, set(target_terms)) if terms_with_grades else {}
    )

    term_stats_list: list[TermStats] = []
    total_grades_in_changed_terms = 0

    for term in target_terms:
        sink = preexisting if term in columns_only_terms else gating
        raw_pdgr_path = repo / "raw" / f"{term}-PDGR.csv"
        raw_dir_path = repo / "raw" / f"{term}-DIR.csv"
        clean_grades_path = repo / "clean" / "grades" / f"{term}.csv"
        clean_dir_path = repo / "clean" / "dir" / f"{term}.csv"

        # 1. Column mismatches and raw/clean row count equality
        raw_pdgr_rows, mm = count_csv_rows_and_mismatches(raw_pdgr_path)
        sink[GATE_COLUMNS].extend(Finding(m) for m in mm)
        raw_dir_rows, mm = count_csv_rows_and_mismatches(raw_dir_path)
        sink[GATE_COLUMNS].extend(Finding(m) for m in mm)
        clean_pdgr_rows, mm = count_csv_rows_and_mismatches(clean_grades_path)
        sink[GATE_COLUMNS].extend(Finding(m) for m in mm)
        clean_dir_rows, mm = count_csv_rows_and_mismatches(clean_dir_path)
        sink[GATE_COLUMNS].extend(Finding(m) for m in mm)

        if raw_pdgr_path.is_file() or clean_grades_path.is_file():
            if raw_pdgr_rows != clean_pdgr_rows:
                sink[GATE_PARITY].append(Finding(
                    f"term {term} PDGR: raw={raw_pdgr_rows} vs clean={clean_pdgr_rows}"
                ))
        if raw_dir_path.is_file() or clean_dir_path.is_file():
            if raw_dir_rows != clean_dir_rows:
                sink[GATE_PARITY].append(Finding(
                    f"term {term} DIR: raw={raw_dir_rows} vs clean={clean_dir_rows}"
                ))

        # 2. Clean grades checks
        term_total_grades = 0
        term_courses: set[tuple[str, str]] = set()
        nonlaw_gpa_checked = 0
        nonlaw_gpa_deltas = 0
        nonlaw_gpa_rate: float | None = None

        if clean_grades_path.is_file():
            rows_in_term: list[dict[str, str]] = []
            with clean_grades_path.open(newline="", encoding="utf-8", errors="replace") as f:
                for row in csv.DictReader(f):
                    rows_in_term.append(row)

            for idx, row in enumerate(rows_in_term):
                src = row.get("source", f"row-{idx + 2}")
                acad = row.get("academic_group_code", "")
                subj = row.get("subject_code", "")
                cnum = row.get("course_number", "")
                cname = row.get("course_name", "")
                sect = row.get("section", "")
                redacted = row.get("redacted", "") == "true"

                term_courses.add((subj, cnum))

                # Leaked footnote / header / glyph checks
                for field in (
                    "course_name",
                    "subject_abbreviation",
                    "subject_short_description",
                    "academic_group_code",
                ):
                    val = row.get(field, "")
                    if "\ufffd" in val or "¿" in val or "\n" in val or "\r" in val:
                        sink[GATE_LEAKED].append(
                            Finding(
                                f"term {term} grades {src} {field}: corrupted/newline {val[:60]!r}",
                                grades_key(GATE_LEAKED, term, row, CHECK_CORRUPTED, field),
                            )
                        )
                    if SUSPICIOUS_TEXT_RE.search(val):
                        sink[GATE_LEAKED].append(
                            Finding(
                                f"term {term} grades {src} {field}: suspicious text {val[:60]!r}",
                                grades_key(GATE_LEAKED, term, row, CHECK_SUSPICIOUS, field),
                            )
                        )

                if not cname.strip():
                    sink[GATE_LEAKED].append(
                        Finding(
                            f"term {term} grades {src} {subj}-{cnum} s={sect}: blank course_name",
                            grades_key(GATE_LEAKED, term, row, CHECK_BLANK, "course_name"),
                        )
                    )

                # cascadeUp title-bleed check:
                # If a course's title in this term is NOT in its historical titles
                # (from other terms) AND equals the next course's title in the same
                # subject (different course_number), flag it.
                if idx + 1 < len(rows_in_term):
                    nxt = rows_in_term[idx + 1]
                    if (
                        nxt.get("subject_code", "") == subj
                        and nxt.get("course_number", "") != cnum
                        and nxt.get("course_name", "") == cname
                        and cname.strip() != ""
                        and not GENERIC_COURSE_NAME_RE.search(cname)
                    ):
                        hist = historical_titles.get((subj, cnum), set())
                        if hist and cname not in hist:
                            sink[GATE_BLEED].append(
                                Finding(
                                    f"term {term} {src} {subj}-{cnum} s={sect} got {cname!r} "
                                    f"(matches next course {subj}-{nxt.get('course_number', '')}, "
                                    f"historical={sorted(hist)[:2]})",
                                    grades_key(
                                        GATE_BLEED,
                                        term,
                                        row,
                                        CHECK_BLEED,
                                        "course_name",
                                        next_course_number=nxt.get("course_number", ""),
                                    ),
                                )
                            )

                # Numeric & percentage checks
                try:
                    num_grades = int(row.get("num_grades", "0"))
                except ValueError:
                    sink[GATE_LEAKED].append(Finding(
                        f"term {term} grades {src}: non-integer num_grades={row.get('num_grades')!r}"
                    ))
                    continue
                term_total_grades += num_grades

                pcts: dict[str, float] = {}
                for gt in GRADE_TYPES:
                    p_str = row.get(f"{gt}_pct", "")
                    if p_str != "":
                        pcts[gt] = float(p_str)

                if redacted:
                    nonzero = {k: v for k, v in pcts.items() if v != 0.0}
                    if nonzero:
                        sink[GATE_REDACTED].append(Finding(
                            f"term {term} {src} {subj}-{cnum} s={sect}: redacted with {nonzero}"
                        ))
                else:
                    pct_sum = sum(pcts.values())
                    if pct_sum > MAX_PCT_SUM:
                        sink[GATE_PCT_SUM].append(Finding(
                            f"term {term} {src} {subj}-{cnum} s={sect}: pct_sum={pct_sum:.2f}%"
                        ))

                    # Recompute non-LAW GPA
                    ave_gpa_str = row.get("ave_gpa", "")
                    letter_pct_sum = sum(pcts.get(g, 0.0) for g in GPA_WEIGHTS)
                    if acad != "LAW" and ave_gpa_str != "" and letter_pct_sum > 0:
                        rep_gpa = float(ave_gpa_str)
                        calc_gpa = (
                            sum(GPA_WEIGHTS[g] * pcts.get(g, 0.0) for g in GPA_WEIGHTS)
                            / letter_pct_sum
                        )
                        nonlaw_gpa_checked += 1
                        if abs(calc_gpa - rep_gpa) > GPA_DELTA_TOLERANCE:
                            nonlaw_gpa_deltas += 1

            if nonlaw_gpa_checked > 0:
                nonlaw_gpa_rate = nonlaw_gpa_deltas / nonlaw_gpa_checked
                if (
                    term not in KNOWN_HISTORICAL_GPA_BUG_TERMS
                    and nonlaw_gpa_rate > MAX_NONLAW_GPA_DELTA_RATE
                ):
                    sink[GATE_GPA].append(Finding(
                        f"term {term}: {nonlaw_gpa_deltas}/{nonlaw_gpa_checked} "
                        f"({nonlaw_gpa_rate * 100:.2f}% > {MAX_NONLAW_GPA_DELTA_RATE * 100:.1f}%)"
                    ))

        total_grades_in_changed_terms += term_total_grades

        # 3. Clean DIR checks
        if clean_dir_path.is_file():
            with clean_dir_path.open(newline="", encoding="utf-8", errors="replace") as f:
                for lineno, row in enumerate(csv.DictReader(f), start=2):
                    src = row.get("source", f"row-{lineno}")
                    iid = row.get("instructor_id", "").strip()
                    iname = row.get("instructor_name", "").strip()
                    if iid and not iname:
                        sink[GATE_BLANK_INSTRUCTOR].append(
                            Finding(
                                f"term {term} dir {src}: instructor_id={iid} has blank name",
                                dir_key(
                                    GATE_BLANK_INSTRUCTOR,
                                    term,
                                    row,
                                    CHECK_BLANK_INSTRUCTOR,
                                    "instructor_name",
                                ),
                            )
                        )
                    for field in (
                        "subject_name",
                        "facility",
                        "academic_group_code",
                        "instructor_name",
                    ):
                        val = row.get(field, "")
                        if "\ufffd" in val or "¿" in val or "\n" in val or "\r" in val:
                            sink[GATE_LEAKED].append(
                                Finding(
                                    f"term {term} dir {src} {field}: corrupted/newline "
                                    f"{val[:60]!r}",
                                    dir_key(GATE_LEAKED, term, row, CHECK_CORRUPTED, field),
                                )
                            )
                        if SUSPICIOUS_TEXT_RE.search(val):
                            sink[GATE_LEAKED].append(
                                Finding(
                                    f"term {term} dir {src} {field}: suspicious text {val[:60]!r}",
                                    dir_key(GATE_LEAKED, term, row, CHECK_SUSPICIOUS, field),
                                )
                            )

        # 4. Grades-to-sections join rate
        join_rate: float | None = None
        tbl_grades_path = repo / "tables" / "grades" / f"{term}.csv"
        tbl_sections_path = repo / "tables" / "sections" / f"{term}.csv"
        if tbl_grades_path.is_file() and tbl_sections_path.is_file():
            sec_keys: set[tuple[str, str, str]] = set()
            with tbl_sections_path.open(newline="", encoding="utf-8", errors="replace") as f:
                for r in csv.DictReader(f):
                    sec_keys.add((r["subject_code"], r["course_number"], r["section"]))
            g_tot = 0
            g_hit = 0
            with tbl_grades_path.open(newline="", encoding="utf-8", errors="replace") as f:
                for r in csv.DictReader(f):
                    g_tot += 1
                    if (r["subject_code"], r["course_number"], r["section"]) in sec_keys:
                        g_hit += 1
            if g_tot > 0:
                join_rate = g_hit / g_tot
                if join_rate < MIN_JOIN_RATE:
                    sink[GATE_JOIN].append(Finding(
                        f"term {term}: {g_hit}/{g_tot} ({join_rate * 100:.2f}% < {MIN_JOIN_RATE * 100:.1f}%)"
                    ))

        # 5. Term files the pull request deletes or empties. The checks above read only rows that
        # exist, so without this a term that disappears passes them all and merges by itself. The
        # row drop below can't catch the first report of a season, which has none to compare with.
        for rel_path in changed_files:
            if extract_changed_terms([rel_path]) != [term]:
                continue
            if not (repo / rel_path).is_file():
                sink[GATE_ROW_DROP].append(Finding(f"term {term}: {rel_path} was deleted"))
            elif count_csv_rows_and_mismatches(repo / rel_path)[0] == 0:
                sink[GATE_ROW_DROP].append(Finding(f"term {term}: {rel_path} has no rows"))

        # 6. Row drop vs previous same-season term.
        prev_pdgr_term, prev_pdgr_rows = find_previous_same_season_term(
            term, all_pdgr_counts, pdgr_layouts
        )
        prev_dir_term, prev_dir_rows = find_previous_same_season_term(term, all_dir_counts)
        # A row drop is only pre-existing when the term it compares with is unchanged too.
        changed_terms = set(target_terms) - columns_only_terms
        drop_sink = (
            gating if prev_pdgr_term in changed_terms or prev_dir_term in changed_terms else sink
        )
        prev_term = prev_pdgr_term if prev_pdgr_term is not None else prev_dir_term

        pdgr_delta_pct: float | None = None
        if clean_grades_path.is_file() and prev_pdgr_rows:
            frac = (clean_pdgr_rows - prev_pdgr_rows) / prev_pdgr_rows
            pdgr_delta_pct = frac * 100.0
            if frac < -MAX_ROW_DROP_FRACTION:
                drop_sink[GATE_ROW_DROP].append(Finding(
                    f"term {term} PDGR: {clean_pdgr_rows:,} vs {prev_pdgr_rows:,} "
                    f"in {prev_pdgr_term} ({pdgr_delta_pct:+.1f}%)"
                ))

        dir_delta_pct: float | None = None
        if clean_dir_path.is_file() and prev_dir_rows:
            frac = (clean_dir_rows - prev_dir_rows) / prev_dir_rows
            dir_delta_pct = frac * 100.0
            if frac < -MAX_ROW_DROP_FRACTION:
                drop_sink[GATE_ROW_DROP].append(Finding(
                    f"term {term} DIR: {clean_dir_rows:,} vs {prev_dir_rows:,} "
                    f"in {prev_dir_term} ({dir_delta_pct:+.1f}%)"
                ))

        term_stats_list.append(
            TermStats(
                term=term,
                season=term_season(term),
                pdgr_rows=clean_pdgr_rows,
                dir_rows=clean_dir_rows,
                prev_same_season_term=prev_term,
                prev_pdgr_rows=prev_pdgr_rows,
                prev_dir_rows=prev_dir_rows,
                prev_pdgr_term=prev_pdgr_term,
                prev_dir_term=prev_dir_term,
                pdgr_layout=pdgr_layouts.get(term, DEFAULT_REPORT_LAYOUT),
                pdgr_delta_pct=round(pdgr_delta_pct, 2) if pdgr_delta_pct is not None else None,
                dir_delta_pct=round(dir_delta_pct, 2) if dir_delta_pct is not None else None,
                total_grades=term_total_grades,
                unique_courses=len(term_courses),
                join_rate=round(join_rate * 100.0, 2) if join_rate is not None else None,
                nonlaw_gpa_delta_rate=(
                    round(nonlaw_gpa_rate * 100.0, 3) if nonlaw_gpa_rate is not None else None
                ),
            )
        )

    # Check tables/instructors.csv for newly added blank names
    inst_path = repo / "tables" / "instructors.csv"
    if inst_path.is_file() and (
        "tables/instructors.csv" in changed_files or all_terms or not changed_files
    ):
        head_blanks = load_blank_instructor_ids(
            inst_path.read_text(encoding="utf-8", errors="replace")
        )
        if base_ref:
            base_text = git_show_file(repo, base_ref, "tables/instructors.csv")
            base_blanks = load_blank_instructor_ids(base_text) if base_text is not None else set()
            new_blanks = sorted(head_blanks - base_blanks)
        else:
            new_blanks = sorted(head_blanks)
        for iid in new_blanks:
            gating[GATE_BLANK_INSTRUCTOR].append(Finding(
                f"tables/instructors.csv: blank instructor name for id={iid}"
            ))

    used: dict[FindingKey, int] = {}
    gating_kept, excused = excuse_verified(gating, verified.exceptions, used)
    preexisting_kept, preexisting_excused = excuse_verified(
        preexisting, verified.exceptions, used
    )
    for gate, n in preexisting_excused.items():
        excused[gate] = excused.get(gate, 0) + n

    gates = term_gates(gating_kept, excused)
    gates.append(check_verified(repo, verified, used, set(target_terms)))
    gates.extend(sections_column_gates(sections_changes))

    if pin_violations:
        gates.append(
            GateResult(
                name="Valid pdf-archive.rev SHA",
                passed=False,
                summary=pin_violations[0],
                details=tuple(pin_violations),
            )
        )

    all_gates_passed = all(g.passed for g in gates)
    auto_merge_eligible = narrow_scope_ok and all_gates_passed
    subjects_count, courses_count, instructors_count = count_corpus_entities(repo)

    return VetReport(
        changed_files=tuple(changed_files),
        non_data_files=tuple(non_data_files),
        narrow_scope_ok=narrow_scope_ok,
        all_gates_passed=all_gates_passed,
        auto_merge_eligible=auto_merge_eligible,
        changed_terms=tuple(target_terms),
        term_stats=tuple(term_stats_list),
        total_grades_in_changed_terms=total_grades_in_changed_terms,
        subjects_count=subjects_count,
        courses_count=courses_count,
        instructors_count=instructors_count,
        gates=tuple(gates),
        sections_column_changes=tuple(sections_changes),
        columns_only_terms=tuple(sorted(columns_only_terms & set(target_terms))),
        preexisting_findings=tuple(g for g in term_gates(preexisting_kept) if not g.passed),
        excused_counts=tuple((g.name, excused[g.name]) for g in gates if excused.get(g.name)),
        verified_exceptions=len(verified.exceptions),
        report_layouts=tuple(sorted(pdgr_layouts.items())),
    )


def format_delta(delta_pct: float | None, prev_term: int | None) -> str:
    if delta_pct is None or prev_term is None:
        return "n/a"
    return f"{delta_pct:+.1f}% vs {prev_term}"


def render_markdown(report: VetReport) -> str:
    verdict = "PASS" if report.all_gates_passed else "FAIL"
    if not report.changed_files:
        scope_label = "no files changed"
    elif report.narrow_scope_ok:
        scope_label = "data-only"
    else:
        scope_label = "non-data changes detected"
    auto_label = "eligible" if report.auto_merge_eligible else "manual review required"

    lines: list[str] = [
        SCORECARD_MARKER,
        f"## Course Data Vetting Scorecard: {verdict}",
        "",
        f"- **Scope:** `{scope_label}` ({len(report.changed_files)} changed files)",
        f"- **Auto-merge eligibility:** `{auto_label}`",
        f"- **Changed terms:** {', '.join(str(t) for t in report.changed_terms) if report.changed_terms else 'none'}",
        f"- **Total grades in changed terms:** {report.total_grades_in_changed_terms:,}",
        f"- **Corpus totals:** {report.subjects_count:,} subjects, {report.courses_count:,} courses, {report.instructors_count:,} instructors",
        "",
    ]

    if report.non_data_files:
        lines.append("### Non-data files modified (disables auto-merge)")
        lines.append("")
        for path in report.non_data_files[:20]:
            lines.append(f"- `{path}`")
        if len(report.non_data_files) > 20:
            lines.append(f"- ... and {len(report.non_data_files) - 20} more")
        lines.append("")

    if report.term_stats:
        lines.extend(
            [
                "### Changed Terms",
                "",
                "| Term | Season | PDGR rows | PDGR delta | DIR rows | DIR delta | Grades | Join rate | Non-LAW GPA delta |",
                "| --- | --- | ---: | --- | ---: | --- | ---: | ---: | ---: |",
            ]
        )
        for ts in report.term_stats:
            join_str = f"{ts.join_rate:.2f}%" if ts.join_rate is not None else "n/a"
            gpa_str = (
                f"{ts.nonlaw_gpa_delta_rate:.2f}%"
                if ts.nonlaw_gpa_delta_rate is not None
                else "n/a"
            )
            lines.append(
                f"| `{ts.term}` | {ts.season} | {ts.pdgr_rows:,} | "
                f"{format_delta(ts.pdgr_delta_pct, ts.prev_pdgr_term)} | "
                f"{ts.dir_rows:,} | "
                f"{format_delta(ts.dir_delta_pct, ts.prev_dir_term)} | "
                f"{ts.total_grades:,} | {join_str} | {gpa_str} |"
            )
        lines.append("")

    lines.extend(
        [
            "### Data-Quality Gates",
            "",
            "| Gate | Status | Result |",
            "| --- | --- | --- |",
        ]
    )
    for g in report.gates:
        status = "PASS" if g.passed else "FAIL"
        lines.append(f"| {g.name} | {status} | {g.summary} |")

    excused_total = sum(n for _, n in report.excused_counts)
    lines.extend(
        [
            "",
            f"**Excused by verified exceptions:** {excused_total:,} findings"
            + (
                " (" + ", ".join(f"{name}: {n:,}" for name, n in report.excused_counts) + ")"
                if report.excused_counts
                else ""
            )
            + f" by the {report.verified_exceptions:,} exceptions in `{VERIFIED_PATH}`, each a "
            "value the source PDF really prints.",
        ]
    )
    if report.report_layouts:
        listed = ", ".join(f"`{t}` ({layout})" for t, layout in report.report_layouts)
        lines.extend(
            [
                "",
                f"**Report layouts:** PDGR row counts compare like with like. Reports with a "
                f"layout other than {DEFAULT_REPORT_LAYOUT}, {listed}, compare with the nearest "
                "earlier same-season report of their layout, and other terms skip them.",
            ]
        )

    if report.sections_column_changes:
        lines.extend(
            [
                "",
                "### Sections column additions",
                "",
                "Each file below gained columns. Its old columns must match the base row for "
                "row, and its new columns must cite the section's first DIR line.",
                "",
                "<details><summary>Per term</summary>",
                "",
                "| Term | Added | Rows | Old columns | New-column problems | Blanks | PDF pages |",
                "| --- | --- | ---: | --- | ---: | --- | ---: |",
            ]
        )
        for c in report.sections_column_changes:
            old = (
                "identical"
                if c.old_columns_identical
                else f"{c.old_column_problem_count:,} changed"
            )
            blanks = ", ".join(f"{name} {n:,}" for name, n in c.blanks if n) or "none"
            pages = f"{c.dir_pdf_pages:,}" if c.dir_pdf_pages is not None else "unknown"
            lines.append(
                f"| `{c.term}` | {', '.join(c.added_columns)} | {c.rows:,} | {old} | "
                f"{c.new_column_problem_count:,} | {blanks} | {pages} |"
            )
        lines.extend(["", "</details>"])

    if report.preexisting_findings:
        terms = ", ".join(str(t) for t in report.columns_only_terms)
        lines.extend(
            [
                "",
                "### Pre-existing, unchanged findings",
                "",
                "These terms' only change is new sections columns, with every old column "
                "identical, so their grades and DIR files are as they are on the base. Their "
                f"findings are reported here and don't fail this pull request: {terms}.",
                "",
                "| Check | Findings |",
                "| --- | --- |",
            ]
        )
        for g in report.preexisting_findings:
            lines.append(f"| {g.name} | {g.summary} |")
        for g in report.preexisting_findings:
            lines.append("")
            lines.append(f"**{g.name}** (pre-existing, unchanged)")
            for detail in g.details:
                lines.append(f"- `{detail}`")

    failed_details = [g for g in report.gates if not g.passed and g.details]
    if failed_details:
        lines.append("")
        lines.append("### Failure Details")
        for g in failed_details:
            lines.append("")
            lines.append(f"**{g.name}**")
            for detail in g.details:
                lines.append(f"- `{detail}`")

    lines.append("")
    return "\n".join(lines)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Vet a madgrades-course-data pull request and emit a scorecard."
    )
    parser.add_argument("--repo", type=Path, default=Path("."), help="Path to git repository")
    parser.add_argument("--base-ref", type=str, default=None, help="Base git ref for diff")
    parser.add_argument("--head-ref", type=str, default="HEAD", help="Head git ref for diff")
    parser.add_argument(
        "--changed-files",
        type=str,
        default=None,
        help="Comma-separated list of changed files (overrides git diff)",
    )
    parser.add_argument(
        "--all-terms",
        action="store_true",
        help="Audit all terms in the repository regardless of git diff",
    )
    parser.add_argument(
        "--dir-pdfs",
        type=Path,
        default=None,
        help="Directory of <term>-dir.pdf files, to check sections' pdf_page against page counts",
    )
    parser.add_argument("--markdown-out", type=Path, default=None, help="Write Markdown scorecard")
    parser.add_argument("--json-out", type=Path, default=None, help="Write JSON summary")
    parser.add_argument(
        "--no-fail",
        action="store_true",
        help="Exit 0 even when data-quality gates fail (useful before posting PR comment)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    repo = args.repo.resolve()

    if args.changed_files is not None:
        changed = [p.strip() for p in args.changed_files.split(",") if p.strip()]
    elif args.base_ref:
        changed = git_changed_files(repo, args.base_ref, args.head_ref)
    else:
        changed = []

    report = vet_repository(
        repo=repo,
        changed_files=changed,
        base_ref=args.base_ref,
        head_ref=args.head_ref,
        all_terms=args.all_terms,
        dir_pdfs=args.dir_pdfs,
    )
    markdown = render_markdown(report)

    if args.markdown_out:
        args.markdown_out.parent.mkdir(parents=True, exist_ok=True)
        args.markdown_out.write_text(markdown, encoding="utf-8")
    else:
        print(markdown)

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(asdict(report), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    if not report.all_gates_passed and not args.no_fail:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
