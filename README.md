# madgrades-course-data

UW–Madison grade distributions and course schedules as CSVs, for every term since fall 1996.

## Background

UW–Madison's registrar publishes grade distributions and course schedules (Departmental Instructional Reports, or DIRs) as PDFs. [madgrades-pdf-archive](https://github.com/Madgrades/madgrades-pdf-archive) collects them, and [madgrades-extractor](https://github.com/Madgrades/madgrades-extractor) turns them into the CSVs here. Every change to the data is a commit, so its history shows exactly what changed and why.

## Data

The data comes in three layers, each built from the one before.

### Tables

Most people want [`tables/`](tables): relational tables with one row per key, joinable on their shared columns.

- `subjects.csv` and `instructors.csv` list every subject and instructor, with their current names.
- `offerings/<term>.csv` lists the courses offered each term, with their titles and cross-listings.
- `sections/<term>.csv`, `meetings/<term>.csv` and `teachings/<term>.csv` describe each section, when and where it meets, and who teaches it.
- `grades/<term>.csv` has each section's grade distribution.
- `catalog_course/<edition>.csv`, `catalog_listing/<edition>.csv`, `catalog_designation/<edition>.csv`, `catalog_requisite/<edition>.csv` (each requisite as text, status and parsed tree) and `catalog_requisite_edge/<edition>.csv` have every course in a Guide catalog edition: its title, credits, description, learning outcomes, requisites, the page and column it is printed on, its cross-listings, its designations, and each course its requisites name.
- `program/<edition>.csv`, `program_requirement_group/<edition>.csv`, `program_requirement_item/<edition>.csv` and `program_requirement_range/<edition>.csv` have every major, certificate, minor and named option in the edition's undergraduate Guide, with its requirement tables: each group's label and credits, each course row (courses taken together, alternatives) and course number ranges, with the page and column printed on.
- `cdr_major/<edition>.csv` has the Universities of Wisconsin's CDR major codes list: each major's CIP code and the degrees it grants by level.
- `program_cip/<edition>.csv` links each Guide major and option to a CIP code by rules alone (the extractor's [output docs](https://github.com/Madgrades/madgrades-extractor/blob/main/docs/output.md#programs) give them), with the reason for each one left unlinked.
- `dapir_rank/<edition>.csv` has DAPIR's 100 largest courses for an academic year, by fall, spring and both.

An `<edition>` is an academic year and its edition number in the PDF archive's manifest, such as `2025-26.1` for the fall catalog and `2025-26.2` for its spring update. Each row of those tables starts with the archive's `edition_id` (`guide-catalog:ay:2025-26:1`) and the `period_id` it describes: `ay:2025-26` for an academic year, or `term:1262` for one term's list.

Sections with 5 or fewer grades are redacted by the registrar. Their grades are blank, meaning unknown, rather than zero. The reports don't say which courses are cross-listed, so `offerings` infers it. The extractor's [README](https://github.com/Madgrades/madgrades-extractor#normalizing-optional) describes every table and column.

### Clean and raw files

[`clean/`](clean) has each report's rows as printed, but with the same columns and types for every term. `clean/guide-catalog/<edition>/` has a catalog edition's courses with their requisites read into a tree (`requisites.jsonl`) and a coverage report, `clean/guide-programs/<edition>/` its programs and their requirement groups, items and ranges, `clean/cdr-major-codes/<edition>.csv` one row per major and degree, and `clean/dapir-top-100/<edition>.csv` a workbook's ranked rows. The extractor's [output docs](https://github.com/Madgrades/madgrades-extractor/blob/main/docs/output.md#catalog) describe their columns.

[`raw/`](raw) is the extractor's output, faithful to each PDF or workbook. `raw/guide-catalog/<edition>/entries.csv` has one row per printed catalog entry: its page and column, the header, credits and description as printed, and each labelled field with its label; `toc.csv` has the table of contents' subject lines. `raw/guide-programs/<edition>/` has the undergraduate Guide's contents lines, headings, the prose of sections with a requirement table, the numbers of footnotes with the line each is on, and every line of every requirement table, its words under the column header they start below, with page, column and line. `raw/cdr-major-codes/<edition>.csv` has each row of the CDR list as printed. `raw/dapir-top-100/<edition>.csv` has every row of every sheet by row number and column letter.

Only `raw/` is read from the archive. `clean/` is derived from `raw/` alone and `tables/` from `clean/` alone.

## Usage

The tables are also on [Kaggle](https://www.kaggle.com/datasets/Madgrades/uw-madison-courses), combined into one CSV per table and a SQLite database, with a [getting-started notebook](https://www.kaggle.com/code/keenant/getting-started-with-uw-madison-grades).

The CSVs work with any tool. For example, the average section GPA by term with [DuckDB](https://duckdb.org):

```sql
SELECT term_code, round(avg(ave_gpa), 2) AS gpa
FROM 'tables/grades/*.csv'
GROUP BY term_code
ORDER BY term_code;
```

## How new reports arrive

New reports reach the data, and the Madgrades API, with no one acting, and stop at a pull request whenever a check fails:

1. [madgrades-pdf-archive](https://github.com/Madgrades/madgrades-pdf-archive) collects the registrar's new PDFs.
2. Every day, [`sync-pdf-archive.yml`](.github/workflows/sync-pdf-archive.yml) checks the archive. When it has moved, the workflow regenerates `raw/`, `clean/` and `tables/` with the pinned extractor and opens a pull request from `sync/pdf-archive` that updates them and `pdf-archive.rev`.
3. Four checks run on it: `raw/` and `clean/`/`tables/` must match a fresh regeneration, the Guide catalog's, its programs', the CDR list's and DAPIR's three layers must match ones regenerated end to end from the archive ([`sources.yml`](.github/workflows/sources.yml)), and [`vet-pr.yml`](.github/workflows/vet-pr.yml) scores the data (row counts, percentages, GPAs, joins) against the terms before it and reads the changed terms' PDFs a second time without the extractor ([`reread_pdfs.py`](scripts/reread_pdfs.py)). When every gate passes and the pull request only changes data, the vet job enables auto-merge, and `main`'s branch rules make GitHub wait for all four checks.
4. After the merge, the sync workflow starts `main`'s checks and the Kaggle publish.
5. [`notify-course-db.yml`](.github/workflows/notify-course-db.yml) starts [madgrades-course-db](https://github.com/Madgrades/madgrades-course-db)'s sync whenever `main` moves, so it bumps its submodule to the new `main`, builds and checks its database, and publishes a release within about half an hour. The release reaches the beta minutes later and production after an hour on the beta.

The pull requests are opened with the Actions token, which starts no workflows by itself, so the sync workflow dispatches each check and they report back to the pull request as commit statuses.

## Contributing

The data is generated, so fixes go into the extractor. To report an error, or to ask for a name to be corrected or removed, open an issue on [madgrades-extractor](https://github.com/Madgrades/madgrades-extractor/issues). See [CONTRIBUTING.md](CONTRIBUTING.md) to regenerate the data.

## License

[CC0 1.0](LICENSE): public domain.
