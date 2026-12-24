# Contributing

Thanks for helping improve the data.

## Reporting a problem

Errors in the data, and requests to correct or remove a name, belong in [madgrades-extractor's issues](https://github.com/Madgrades/madgrades-extractor/issues), since the extractor produces everything here.

## Regenerating the data

Every file here is generated, so pull requests change it by regenerating it rather than by editing it. The extractor version is pinned in [`compose.yaml`](compose.yaml).

You'll need Docker and a [madgrades-pdf-archive](https://github.com/Madgrades/madgrades-pdf-archive) checkout next to this repo (or set `PDF_ARCHIVE` to its path). Then run each layer in turn:

```bash
docker compose run --rm -u "$(id -u):$(id -g)" extractor extract -o raw /archive/grades /archive/dir
```

The Guide catalog PDFs are the archive's release assets and the DAPIR workbooks are in its checkout. This script downloads each courses and undergraduate PDF into the checkout, checks its sha256, names each edition from the archive's manifest (such as `2025-26.1`) and writes their raw layers into `raw/guide-catalog/`, `raw/guide-programs/`, `raw/cdr-major-codes/` and `raw/dapir-top-100/`:

```bash
scripts/regen-sources.sh ../madgrades-pdf-archive .
```

Then derive `clean/` from `raw/` and `tables/` from `clean/`. The script runs each step in a container that sees only the layer before it, with no network and no archive:

```bash
scripts/derive-layers.sh raw .
```

`scripts/check-layers.py` checks that every source in `clean/` and `tables/` has one in the layer before; CI runs it with the clean and tables check.

Commit all three directories. CI regenerates them and fails if anything differs. Each check is skipped when exactly the same inputs (the data, the extractor image and the PDF archive) already passed, and a daily workflow checks `madgrades-pdf-archive` for new reports and opens a pull request to update `pdf-archive.rev` and regenerate the data.

When the extractor is updated, Dependabot opens a pull request that bumps `compose.yaml`. Regenerate on that branch so the pull request shows how the data changes.

## Vet and verified exceptions

[`scripts/vet_pr.py`](scripts/vet_pr.py) checks every term a pull request touches: row counts, percentages, GPAs, joins, leaked report text, title bleed and blank instructor names. Some findings are values the Registrar's PDF really prints, such as the course title `Spec Topics:Philos-Freshmen`, which matches the check for a leaked "Freshmen" footnote. Each one, once checked against its PDF page, is listed in [`scripts/vet_verified.json`](scripts/vet_verified.json) rather than loosening the check.

An exception names exactly one row and the exact value a gate flags in it: the gate (`leaked_text`, `title_bleed` or `blank_instructor`), the term, the report (`PDGR` or `DIR`), the PDF page, the subject code, course number, section (and component and instructor id for a DIR row), the flagged field and its value. A title-bleed exception also names the next course, whose title the row shares. Its `evidence` gives the PDF's path in [madgrades-pdf-archive](https://github.com/Madgrades/madgrades-pdf-archive), the archive commit it was checked at and a quote of what the page prints. Line numbers aren't part of the match, so a change in how `source` counts lines doesn't stale an exception.

- A finding is excused only when every field matches. Another row with the same title, or the same row with a different value or on another page, still fails.
- Every exception must match exactly one row of the data on every run, whatever the pull request changes, and a `leaked_text` or `blank_instructor` exception in a term vet checks must excuse its finding. One that doesn't is stale and fails vet: fix the data or remove it.
- The scorecard counts the findings each gate excused.

A term file that a pull request deletes or leaves without rows fails vet too, so removing a term on purpose needs a change to the check in the same pull request.

The file also lists PDGR reports whose layout differs from the usual one, grades by lecture section. 1032's report, made in 2003, lists grades by discussion section with Section Total lines, while the reports either side of it, made in 2013, list lecture sections. Vet compares each term's PDGR row count with the nearest earlier term of the same season and layout, so 1042 compares with 1022, not 1032.

Changing the file is a non-data change, so it never auto-merges.

## Second reading

Regenerating the data repeats any mistake the extractor makes, so [`scripts/reread_pdfs.py`](scripts/reread_pdfs.py) reads each changed term's grade and schedule PDFs again with `pdftotext` and its own small parsers, and the vet check fails when a row differs. It also checks each printed Course, Dept. and College Total against the rows filed under it. To run it on every term, which takes about six minutes:

```bash
python3 scripts/reread_pdfs.py --pdf-archive ../madgrades-pdf-archive --all-terms
```

A difference means one of the two misread the PDF, so open the page it names. A new report layout can fail it while the data is right: teach the script the layout and add a test. When the extractor's corrections remove an instructor from more schedule rows, raise that term's count in `INSTRUCTORS_REMOVED`. The Vet PR workflow also reads every term when it's run by hand with `reread_all_terms`.

## Kaggle

When `tables/` changes on `main`, CI publishes it as a new version of the [Kaggle dataset](https://www.kaggle.com/datasets/Madgrades/uw-madison-courses), along with the getting-started notebook in `kaggle/notebook/`. The extractor's `export` command builds the files, and [`kaggle/metadata.jq`](kaggle/metadata.jq) adds Kaggle's metadata. To preview a release:

```bash
docker compose run --rm -u "$(id -u):$(id -g)" extractor export -o export tables
```
