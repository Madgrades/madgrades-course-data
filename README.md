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

[`clean/`](clean) has each report's rows as printed, but with the same columns and types for every term. [`raw/`](raw) is the extractor's output, faithful to each PDF.

## Usage

The tables are also on [Kaggle](https://www.kaggle.com/datasets/Madgrades/uw-madison-courses), combined into one CSV per table and a SQLite database, with a [getting-started notebook](https://www.kaggle.com/code/madgrades/getting-started-with-uw-madison-grades).

The CSVs work with any tool. For example, the average section GPA by term with [DuckDB](https://duckdb.org):

```sql
SELECT term_code, round(avg(ave_gpa), 2) AS gpa
FROM 'tables/grades/*.csv'
GROUP BY term_code
ORDER BY term_code;
```

## Contributing

The data is generated, so fixes go into the extractor. To report an error, or to ask for a name to be corrected or removed, open an issue on [madgrades-extractor](https://github.com/Madgrades/madgrades-extractor/issues). See [CONTRIBUTING.md](CONTRIBUTING.md) to regenerate the data.

## License

[CC BY 4.0](LICENSE) © The Madgrades contributors.
