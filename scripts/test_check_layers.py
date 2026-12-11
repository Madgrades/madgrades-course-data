"""Tests for check-layers.py."""

import importlib.util
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("check_layers", Path(__file__).with_name("check-layers.py"))
check_layers = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_layers)

WORKFLOW = "run: scripts/derive-layers.sh raw \"$RUNNER_TEMP/regen\"\n"


class CheckLayersTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = Path(self.temp.name)
        self.touch(".github/workflows/tables.yml", WORKFLOW)
        for path in (
            "raw/1262-PDGR.csv", "raw/1262-DIR.csv", "clean/grades/1262.csv", "clean/dir/1262.csv",
            "tables/grades/1262.csv", "tables/offerings/1262.csv", "tables/sections/1262.csv",
            "raw/guide-catalog/2025-26.1/entries.csv", "clean/guide-catalog/2025-26.1/courses.csv",
            "tables/catalog_course/2025-26.1.csv", "tables/catalog_listing/2025-26.1.csv",
            "tables/catalog_designation/2025-26.1.csv", "tables/catalog_requisite/2025-26.1.csv",
            "tables/catalog_requisite_edge/2025-26.1.csv",
            "raw/dapir-top-100/2025-26.1.csv", "clean/dapir-top-100/2025-26.1.csv",
            "tables/dapir_rank/2025-26.1.csv",
            "raw/guide-programs/2025-26.1/table_lines.csv",
            "clean/guide-programs/2025-26.1/programs.csv", "tables/program/2025-26.1.csv",
            "tables/program_requirement_group/2025-26.1.csv",
            "tables/program_requirement_item/2025-26.1.csv",
            "tables/program_requirement_range/2025-26.1.csv",
            "raw/cdr-major-codes/2025-26.1.csv", "clean/cdr-major-codes/2025-26.1.csv",
            "tables/cdr_major/2025-26.1.csv", "tables/program_cip/2025-26.1.csv",
        ):
            self.touch(path)

    def tearDown(self):
        self.temp.cleanup()

    def touch(self, path, text=""):
        file = self.repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)

    def test_matching_layers_pass(self):
        self.assertEqual(check_layers.check(self.repo), [])

    def test_a_clean_source_without_raw_fails(self):
        self.touch("clean/guide-catalog/2024-25.1/courses.csv")
        problems = check_layers.check(self.repo)
        self.assertIn("clean/guide-catalog/2024-25.1 has no source in raw/guide-catalog", problems)
        self.assertIn("clean/guide-catalog/2024-25.1 has no tables/catalog_course file", problems)

    def test_a_table_without_clean_fails(self):
        self.touch("tables/dapir_rank/2024-25.1.csv")
        self.touch("tables/teachings/1264.csv")
        problems = check_layers.check(self.repo)
        self.assertIn("tables/dapir_rank/2024-25.1 has no source in clean/dapir-top-100", problems)
        self.assertIn("tables/teachings/1264.csv has no source in clean/dir", problems)

    def test_an_unknown_folder_fails(self):
        self.touch("clean/scorecard/2025.csv")
        self.assertIn(
            "clean/scorecard is no source this check knows: add its layer rule",
            check_layers.check(self.repo),
        )

    def test_the_derived_check_must_not_reach_the_archive(self):
        self.touch(".github/workflows/tables.yml", WORKFLOW + "repository: Madgrades/madgrades-pdf-archive\n")
        self.assertTrue(any("madgrades-pdf-archive" in p for p in check_layers.check(self.repo)))
        self.touch(".github/workflows/tables.yml", "run: extractor clean raw\n")
        self.assertTrue(any("derive-layers.sh" in p for p in check_layers.check(self.repo)))


    def test_a_cip_link_needs_its_programs_edition(self):
        self.touch("tables/program_cip/2024-25.1.csv")
        self.assertIn(
            "tables/program_cip/2024-25.1 has no source in clean/guide-programs",
            check_layers.check(self.repo),
        )

    def test_cip_links_need_a_cdr_list(self):
        for path in ("raw/cdr-major-codes", "clean/cdr-major-codes", "tables/cdr_major"):
            (self.repo / path / "2025-26.1.csv").unlink()
        self.assertEqual(
            ["tables/program_cip has no source in clean/cdr-major-codes"], check_layers.check(self.repo)
        )


if __name__ == "__main__":
    unittest.main()
