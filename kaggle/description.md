Every grade distribution and course schedule the University of Wisconsin–Madison has published, from fall 1996 to today: about 550,000 grade distributions and 650,000 sections, with their meeting times, rooms and instructors.

## Where it comes from

UW–Madison's registrar publishes grade distribution reports and Departmental Instructional Reports (course schedules) as PDFs. [madgrades-extractor](https://github.com/Madgrades/madgrades-extractor) turns them into these tables, and [madgrades-course-data](https://github.com/Madgrades/madgrades-course-data) publishes them, with the full history of every change. This dataset is updated from there automatically.

## Files

Each table comes as a CSV, and all of them together as `madgrades.sqlite`, with typed columns and indexes for joins.

- **grades**: each section's grade distribution, as percentages and counts.
- **sections**: each section of a course, with its enrollment (summer 2006 on).
- **meetings** and **teachings**: when and where each section meets, and who teaches it.
- **offerings**: the courses offered each term, with their titles and cross-listings.
- **subjects** and **instructors**: names for the codes and IDs in the other tables.

`term_code` encodes the term: 1272 is fall 2026 (2 is fall, 4 is spring, 6 is summer, of the academic year ending in 2027).

## Things to know

- The registrar redacts sections with 5 or fewer grades. Their grades are blank, meaning unknown, and `redacted` is 1.
- Grade counts are derived from the printed percentages, so small sections can be off by one.
- The reports don't say which courses are cross-listed, so `offerings` infers it per term. `cross_listing_basis` says how.
- `grades` joins to `sections` on `term_code`, `subject_code`, `course_number` and `section`. Grade reports go back further than the schedules, so older grades have no section.

See the [Getting started](https://www.kaggle.com/code/madgrades/getting-started-with-uw-madison-grades) notebook for examples.

## Corrections

To report an error, or to ask for a name to be corrected or removed, open an issue on [madgrades-extractor](https://github.com/Madgrades/madgrades-extractor/issues).

This dataset is not affiliated with UW–Madison.
