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

```bash
docker compose run --rm -u "$(id -u):$(id -g)" extractor clean --strict -o clean raw
```

```bash
docker compose run --rm -u "$(id -u):$(id -g)" extractor normalize -o tables clean
```

The catalog and DAPIR tables in `clean/guide-catalog/` and `clean/dapir-top-100/` come straight from the archive, not from `raw/`. The script downloads each catalog edition's courses PDF from the archive's release assets into the checkout, checks its sha256, and runs the extractor's `catalog` and `dapir-top100` commands:

```bash
scripts/regen-sources.sh ../madgrades-pdf-archive clean
```

Commit all three directories. CI regenerates them and fails if anything differs. Each check is skipped when exactly the same inputs (the data, the extractor image and the PDF archive) already passed, and a daily workflow checks `madgrades-pdf-archive` for new reports and opens a pull request to update `pdf-archive.rev` and regenerate the data.

When the extractor is updated, Dependabot opens a pull request that bumps `compose.yaml`. Regenerate on that branch so the pull request shows how the data changes.

## Kaggle

When `tables/` changes on `main`, CI publishes it as a new version of the [Kaggle dataset](https://www.kaggle.com/datasets/Madgrades/uw-madison-courses), along with the getting-started notebook in `kaggle/notebook/`. The extractor's `export` command builds the files, and [`kaggle/metadata.jq`](kaggle/metadata.jq) adds Kaggle's metadata. To preview a release:

```bash
docker compose run --rm -u "$(id -u):$(id -g)" extractor export -o export tables
```
