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

Sections with 5 or fewer grades are redacted by the registrar. Their grades are blank, meaning unknown, rather than zero. The reports don't say which courses are cross-listed, so `offerings` infers it. The extractor's [README](https://github.com/Madgrades/madgrades-extractor#normalizing-optional) describes every table and column.

### Clean and raw files

[`clean/`](clean) has each report's rows as printed, but with the same columns and types for every term. It also has two sources read straight from the archive, one folder per edition: `clean/guide-catalog/<year>-<fall|spring>/` has every course in that Guide catalog edition (title, credits, description, requisites as text and as a parsed tree, designations, last taught), and `clean/dapir-top-100/<year>/` has DAPIR's 100 largest courses for each academic year, by fall, spring and both. The extractor's [output docs](https://github.com/Madgrades/madgrades-extractor/blob/main/docs/output.md#catalog) describe their columns. [`raw/`](raw) is the extractor's output, faithful to each PDF.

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
3. Three checks run on it: `raw/` and `clean/`/`tables/` must match a fresh regeneration, and [`vet-pr.yml`](.github/workflows/vet-pr.yml) scores the data (row counts, percentages, GPAs, joins) against the terms before it. When every gate passes and the pull request only changes data, the vet job enables auto-merge, and `main`'s branch rules make GitHub wait for all three checks.
4. After the merge, the sync workflow starts `main`'s checks and the Kaggle publish.
5. [madgrades-course-db](https://github.com/Madgrades/madgrades-course-db) picks up the new `main` the same way, builds and checks its database, and publishes a release, which the API loads within the hour.

The pull requests are opened with the Actions token, which starts no workflows by itself, so the sync workflow dispatches each check and they report back to the pull request as commit statuses.

## Contributing

The data is generated, so fixes go into the extractor. To report an error, or to ask for a name to be corrected or removed, open an issue on [madgrades-extractor](https://github.com/Madgrades/madgrades-extractor/issues). See [CONTRIBUTING.md](CONTRIBUTING.md) to regenerate the data.

## License

[CC0 1.0](LICENSE): public domain.
