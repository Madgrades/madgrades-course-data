# Turns the extractor's datapackage.json into Kaggle's dataset-metadata.json: the dataset-level
# fields from kaggle/dataset-metadata.json, the description from kaggle/description.md, and a
# description and typed schema for every file.
#
#   jq --slurpfile base kaggle/dataset-metadata.json --rawfile description kaggle/description.md \
#     -f kaggle/metadata.jq datapackage.json
$base[0] + {
  description: $description,
  resources: (
    [.resources[] | {
      path,
      description,
      schema: {fields: [.schema.fields[] | {
        name,
        description,
        type: (if .type == "number" then "decimal" else .type end)
      }]}
    }]
    + [
      {path: "madgrades.sqlite", description: "Every table in one SQLite database, with typed columns and indexes for joins."},
      {path: "datapackage.json", description: "A Data Package (datapackage.org) descriptor of the CSVs."}
    ]
  )
}
