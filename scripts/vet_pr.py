#!/usr/bin/env python3
"""Automated PR vetting and data-quality scorecard for madgrades-course-data.

Zero external dependencies (Python 3 stdlib only). Inspects changed files vs a
base ref, enforces narrow data-only scope for auto-merge eligibility, runs
deterministic data-quality gates on changed/new terms, and emits a Markdown
scorecard and JSON summary.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass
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
        ["git", "-C", str(repo), "diff", "--name-only", f"{base_ref}...{head_ref}"],
        capture_output=True,
        text=True,
        check=True,
    )
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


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
    term: int, term_counts: dict[int, int]
) -> tuple[int | None, int | None]:
    season = term_season(term)
    candidates = [t for t in term_counts if t < term and term_season(t) == season and term_counts[t] > 0]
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


def vet_repository(
    repo: Path,
    changed_files: list[str],
    base_ref: str | None = None,
    all_terms: bool = False,
) -> VetReport:
    narrow_scope_ok, non_data_files = check_narrow_scope(changed_files)
    all_pdgr_counts, all_dir_counts = load_all_term_row_counts(repo)

    if all_terms:
        target_terms = sorted(set(all_pdgr_counts) | set(all_dir_counts))
    else:
        target_terms = extract_changed_terms(changed_files)

    # Gate accumulators
    col_mismatches: list[str] = []
    raw_clean_drops: list[str] = []
    pct_sum_violations: list[str] = []
    redacted_nonzero_violations: list[str] = []
    leaked_text_violations: list[str] = []
    gpa_rate_failures: list[str] = []
    join_rate_failures: list[str] = []
    cascade_bleed_violations: list[str] = []
    blank_instructor_violations: list[str] = []
    row_drop_violations: list[str] = []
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
        raw_pdgr_path = repo / "raw" / f"{term}-PDGR.csv"
        raw_dir_path = repo / "raw" / f"{term}-DIR.csv"
        clean_grades_path = repo / "clean" / "grades" / f"{term}.csv"
        clean_dir_path = repo / "clean" / "dir" / f"{term}.csv"

        # 1. Column mismatches and raw/clean row count equality
        raw_pdgr_rows, mm = count_csv_rows_and_mismatches(raw_pdgr_path)
        col_mismatches.extend(mm)
        raw_dir_rows, mm = count_csv_rows_and_mismatches(raw_dir_path)
        col_mismatches.extend(mm)
        clean_pdgr_rows, mm = count_csv_rows_and_mismatches(clean_grades_path)
        col_mismatches.extend(mm)
        clean_dir_rows, mm = count_csv_rows_and_mismatches(clean_dir_path)
        col_mismatches.extend(mm)

        if raw_pdgr_path.is_file() or clean_grades_path.is_file():
            if raw_pdgr_rows != clean_pdgr_rows:
                raw_clean_drops.append(
                    f"term {term} PDGR: raw={raw_pdgr_rows} vs clean={clean_pdgr_rows}"
                )
        if raw_dir_path.is_file() or clean_dir_path.is_file():
            if raw_dir_rows != clean_dir_rows:
                raw_clean_drops.append(
                    f"term {term} DIR: raw={raw_dir_rows} vs clean={clean_dir_rows}"
                )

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
                        leaked_text_violations.append(
                            f"term {term} grades {src} {field}: corrupted/newline {val[:60]!r}"
                        )
                    if SUSPICIOUS_TEXT_RE.search(val):
                        leaked_text_violations.append(
                            f"term {term} grades {src} {field}: suspicious text {val[:60]!r}"
                        )

                if not cname.strip():
                    leaked_text_violations.append(
                        f"term {term} grades {src} {subj}-{cnum} s={sect}: blank course_name"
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
                            cascade_bleed_violations.append(
                                f"term {term} {subj}-{cnum} got {cname!r} "
                                f"(matches next course {subj}-{nxt.get('course_number', '')}, "
                                f"historical={sorted(hist)[:2]})"
                            )

                # Numeric & percentage checks
                try:
                    num_grades = int(row.get("num_grades", "0"))
                except ValueError:
                    leaked_text_violations.append(
                        f"term {term} grades {src}: non-integer num_grades={row.get('num_grades')!r}"
                    )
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
                        redacted_nonzero_violations.append(
                            f"term {term} {src} {subj}-{cnum} s={sect}: redacted with {nonzero}"
                        )
                else:
                    pct_sum = sum(pcts.values())
                    if pct_sum > MAX_PCT_SUM:
                        pct_sum_violations.append(
                            f"term {term} {src} {subj}-{cnum} s={sect}: pct_sum={pct_sum:.2f}%"
                        )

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
                    gpa_rate_failures.append(
                        f"term {term}: {nonlaw_gpa_deltas}/{nonlaw_gpa_checked} "
                        f"({nonlaw_gpa_rate * 100:.2f}% > {MAX_NONLAW_GPA_DELTA_RATE * 100:.1f}%)"
                    )

        total_grades_in_changed_terms += term_total_grades

        # 3. Clean DIR checks
        if clean_dir_path.is_file():
            with clean_dir_path.open(newline="", encoding="utf-8", errors="replace") as f:
                for lineno, row in enumerate(csv.DictReader(f), start=2):
                    src = row.get("source", f"row-{lineno}")
                    iid = row.get("instructor_id", "").strip()
                    iname = row.get("instructor_name", "").strip()
                    if iid and not iname:
                        blank_instructor_violations.append(
                            f"term {term} dir {src}: instructor_id={iid} has blank name"
                        )
                    for field in ("subject_name", "facility", "academic_group_code", "instructor_name"):
                        val = row.get(field, "")
                        if "\ufffd" in val or "¿" in val or "\n" in val or "\r" in val:
                            leaked_text_violations.append(
                                f"term {term} dir {src} {field}: corrupted/newline {val[:60]!r}"
                            )
                        if SUSPICIOUS_TEXT_RE.search(val):
                            leaked_text_violations.append(
                                f"term {term} dir {src} {field}: suspicious text {val[:60]!r}"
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
                    join_rate_failures.append(
                        f"term {term}: {g_hit}/{g_tot} ({join_rate * 100:.2f}% < {MIN_JOIN_RATE * 100:.1f}%)"
                    )

        # 5. Row drop vs previous same-season term
        prev_pdgr_term, prev_pdgr_rows = find_previous_same_season_term(term, all_pdgr_counts)
        prev_dir_term, prev_dir_rows = find_previous_same_season_term(term, all_dir_counts)
        prev_term = prev_pdgr_term if prev_pdgr_term is not None else prev_dir_term

        pdgr_delta_pct: float | None = None
        if clean_pdgr_rows > 0 and prev_pdgr_rows and prev_pdgr_rows > 0:
            frac = (clean_pdgr_rows - prev_pdgr_rows) / prev_pdgr_rows
            pdgr_delta_pct = frac * 100.0
            if frac < -MAX_ROW_DROP_FRACTION:
                row_drop_violations.append(
                    f"term {term} PDGR: {clean_pdgr_rows:,} vs {prev_pdgr_rows:,} "
                    f"in {prev_pdgr_term} ({pdgr_delta_pct:+.1f}%)"
                )

        dir_delta_pct: float | None = None
        if clean_dir_rows > 0 and prev_dir_rows and prev_dir_rows > 0:
            frac = (clean_dir_rows - prev_dir_rows) / prev_dir_rows
            dir_delta_pct = frac * 100.0
            if frac < -MAX_ROW_DROP_FRACTION:
                row_drop_violations.append(
                    f"term {term} DIR: {clean_dir_rows:,} vs {prev_dir_rows:,} "
                    f"in {prev_dir_term} ({dir_delta_pct:+.1f}%)"
                )

        term_stats_list.append(
            TermStats(
                term=term,
                season=term_season(term),
                pdgr_rows=clean_pdgr_rows,
                dir_rows=clean_dir_rows,
                prev_same_season_term=prev_term,
                prev_pdgr_rows=prev_pdgr_rows,
                prev_dir_rows=prev_dir_rows,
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
        head_blanks = load_blank_instructor_ids(inst_path.read_text(encoding="utf-8", errors="replace"))
        if base_ref:
            base_text = git_show_file(repo, base_ref, "tables/instructors.csv")
            base_blanks = load_blank_instructor_ids(base_text) if base_text is not None else set()
            new_blanks = sorted(head_blanks - base_blanks)
        else:
            new_blanks = sorted(head_blanks)
        for iid in new_blanks:
            blank_instructor_violations.append(
                f"tables/instructors.csv: blank instructor name for id={iid}"
            )

    gates: list[GateResult] = [
        GateResult(
            name="Column count consistency",
            passed=len(col_mismatches) == 0,
            summary="0 mismatches" if not col_mismatches else f"{len(col_mismatches)} mismatches",
            details=tuple(col_mismatches[:10]),
        ),
        GateResult(
            name="Raw-to-clean row parity",
            passed=len(raw_clean_drops) == 0,
            summary="0 drops" if not raw_clean_drops else f"{len(raw_clean_drops)} mismatches",
            details=tuple(raw_clean_drops[:10]),
        ),
        GateResult(
            name="Unredacted pct_sum <= 100.5%",
            passed=len(pct_sum_violations) == 0,
            summary="0 violations" if not pct_sum_violations else f"{len(pct_sum_violations)} rows",
            details=tuple(pct_sum_violations[:10]),
        ),
        GateResult(
            name="Redacted rows have zero pcts",
            passed=len(redacted_nonzero_violations) == 0,
            summary=(
                "0 violations"
                if not redacted_nonzero_violations
                else f"{len(redacted_nonzero_violations)} rows"
            ),
            details=tuple(redacted_nonzero_violations[:10]),
        ),
        GateResult(
            name="No leaked footnotes, headers, or bad glyphs",
            passed=len(leaked_text_violations) == 0,
            summary=(
                "0 violations"
                if not leaked_text_violations
                else f"{len(leaked_text_violations)} rows"
            ),
            details=tuple(leaked_text_violations[:10]),
        ),
        GateResult(
            name="Non-LAW GPA delta rate <= 1.0%",
            passed=len(gpa_rate_failures) == 0,
            summary="within threshold" if not gpa_rate_failures else "; ".join(gpa_rate_failures),
            details=tuple(gpa_rate_failures[:10]),
        ),
        GateResult(
            name="Grades-to-sections join rate >= 96.0%",
            passed=len(join_rate_failures) == 0,
            summary="within threshold" if not join_rate_failures else "; ".join(join_rate_failures),
            details=tuple(join_rate_failures[:10]),
        ),
        GateResult(
            name="No cascadeUp title bleed",
            passed=len(cascade_bleed_violations) == 0,
            summary=(
                "0 suspects"
                if not cascade_bleed_violations
                else f"{len(cascade_bleed_violations)} suspects"
            ),
            details=tuple(cascade_bleed_violations[:10]),
        ),
        GateResult(
            name="No blank instructor names",
            passed=len(blank_instructor_violations) == 0,
            summary=(
                "0 blank names"
                if not blank_instructor_violations
                else f"{len(blank_instructor_violations)} blank names"
            ),
            details=tuple(blank_instructor_violations[:10]),
        ),
        GateResult(
            name="No >15% row drop vs prior same-season term",
            passed=len(row_drop_violations) == 0,
            summary="within threshold" if not row_drop_violations else "; ".join(row_drop_violations),
            details=tuple(row_drop_violations[:10]),
        ),
    ]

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
                f"{format_delta(ts.pdgr_delta_pct, ts.prev_same_season_term)} | "
                f"{ts.dir_rows:,} | "
                f"{format_delta(ts.dir_delta_pct, ts.prev_same_season_term)} | "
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
        all_terms=args.all_terms,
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
