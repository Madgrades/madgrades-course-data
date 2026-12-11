#!/usr/bin/env python3
"""Checks that every source in clean/ and tables/ comes from the layer before it.

raw/ is what the extractor reads from each PDF or workbook; clean/ is derived from raw/ alone and
tables/ from clean/ alone (scripts/derive-layers.sh runs each step seeing only the layer before).
This fails when a clean or tables file has no source in the layer before, when a raw source has
no clean file, when clean/ or tables/ holds a folder no layer rule knows, or when the clean and
tables check stops deriving through derive-layers.sh or gains access to the archive.

Usage: scripts/check-layers.py [REPO]
"""

import re
import sys
from pathlib import Path

GRADE_TABLES = {"grades": "grades", "sections": "dir", "meetings": "dir", "teachings": "dir"}
CATALOG_TABLES = (
    "catalog_course",
    "catalog_listing",
    "catalog_designation",
    "catalog_requisite",
    "catalog_requisite_edge",
)
PROGRAM_TABLES = (
    "program",
    "program_requirement_group",
    "program_requirement_item",
    "program_requirement_range",
)
EDITION = re.compile(r"^[0-9]{4}-[0-9]{2}\.[0-9]+$")


def stems(folder: Path, suffix: str = ".csv") -> set[str]:
    return {p.name[: -len(suffix)] for p in folder.glob(f"*{suffix}")} if folder.is_dir() else set()


def dirs(folder: Path) -> set[str]:
    return {p.name for p in folder.iterdir() if p.is_dir()} if folder.is_dir() else set()


def check(repo: Path) -> list[str]:
    raw, clean, tables = repo / "raw", repo / "clean", repo / "tables"
    problems = []

    def same(what: str, have: set[str], source: str, sources: set[str]) -> None:
        for name in sorted(have - sources):
            problems.append(f"{what}/{name} has no source in {source}")
        for name in sorted(sources - have):
            problems.append(f"{source}/{name} has no {what} file")

    # Grade reports and DIRs: raw/<term>-PDGR.csv and raw/<term>-DIR.csv.
    raw_files = stems(raw)
    pdgr = {s[: -len("-PDGR")] for s in raw_files if s.endswith("-PDGR")}
    dir_ = {s[: -len("-DIR")] for s in raw_files if s.endswith("-DIR")}
    same("clean/grades", stems(clean / "grades"), "raw (-PDGR.csv)", pdgr)
    same("clean/dir", stems(clean / "dir"), "raw (-DIR.csv)", dir_)
    clean_terms = {"grades": stems(clean / "grades"), "dir": stems(clean / "dir")}
    for table, layer in GRADE_TABLES.items():
        for term in sorted(stems(tables / table) - clean_terms[layer]):
            problems.append(f"tables/{table}/{term}.csv has no source in clean/{layer}")
    for term in sorted(stems(tables / "offerings") - clean_terms["grades"] - clean_terms["dir"]):
        problems.append(f"tables/offerings/{term}.csv has no source in clean/grades or clean/dir")

    # The Guide catalog: a folder per edition in raw/ and clean/, a file per edition in tables/.
    catalog = dirs(clean / "guide-catalog")
    same("clean/guide-catalog", catalog, "raw/guide-catalog", dirs(raw / "guide-catalog"))
    for table in CATALOG_TABLES:
        same(f"tables/{table}", stems(tables / table), "clean/guide-catalog", catalog)

    # DAPIR's top-100 lists: a file per edition in each layer.
    dapir = stems(clean / "dapir-top-100")
    same("clean/dapir-top-100", dapir, "raw/dapir-top-100", stems(raw / "dapir-top-100"))
    same("tables/dapir_rank", stems(tables / "dapir_rank"), "clean/dapir-top-100", dapir)

    # The Guide's programs, from the same editions' undergraduate PDFs, laid out like the catalog.
    programs = dirs(clean / "guide-programs")
    same("clean/guide-programs", programs, "raw/guide-programs", dirs(raw / "guide-programs"))
    for table in PROGRAM_TABLES:
        same(f"tables/{table}", stems(tables / table), "clean/guide-programs", programs)

    # The CDR major codes lists: a file per edition in each layer.
    cdr = stems(clean / "cdr-major-codes")
    same("clean/cdr-major-codes", cdr, "raw/cdr-major-codes", stems(raw / "cdr-major-codes"))
    same("tables/cdr_major", stems(tables / "cdr_major"), "clean/cdr-major-codes", cdr)
    # The CIP links join the two clean sources: one per programs edition, when a list exists.
    if cdr:
        same("tables/program_cip", stems(tables / "program_cip"), "clean/guide-programs", programs)
    elif stems(tables / "program_cip"):
        problems.append("tables/program_cip has no source in clean/cdr-major-codes")

    sources = ("guide-catalog", "guide-programs", "cdr-major-codes", "dapir-top-100")
    for name in sorted(
        dirs(raw / "guide-catalog") | dirs(raw / "guide-programs") | stems(raw / "cdr-major-codes")
        | stems(raw / "dapir-top-100")
    ):
        if not EDITION.match(name):
            problems.append(f"raw source {name} is not named for an edition, like 2025-26.1")

    known_clean = {"grades", "dir", *sources}
    known_tables = set(GRADE_TABLES) | {
        "offerings", "dapir_rank", "cdr_major", "program_cip", *CATALOG_TABLES, *PROGRAM_TABLES
    }
    for name in sorted(dirs(clean) - known_clean):
        problems.append(f"clean/{name} is no source this check knows: add its layer rule")
    for name in sorted(dirs(tables) - known_tables):
        problems.append(f"tables/{name} is no source this check knows: add its layer rule")
    for name in sorted(dirs(raw) - set(sources)):
        problems.append(f"raw/{name} is no source this check knows: add its layer rule")

    # The derived layers' check must derive through derive-layers.sh, without the archive.
    workflow = (repo / ".github/workflows/tables.yml").read_text()
    if "scripts/derive-layers.sh" not in workflow:
        problems.append("tables.yml no longer derives clean/ and tables/ with scripts/derive-layers.sh")
    for needle in ("madgrades-pdf-archive", "releases/download", "PDF_ARCHIVE", "regen-sources"):
        if needle in workflow:
            problems.append(f"tables.yml mentions {needle}: the derived layers must not reach the archive")
    return problems


def main() -> int:
    problems = check(Path(sys.argv[1] if len(sys.argv) > 1 else "."))
    for problem in problems:
        print(f"::error::{problem}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
