# Dataset Marketplace

> **Status: Shipped.** Limit: uploaded data is not malware-scanned yet: download only data you trust.

The **Marketplace** is where you find datasets to use in a workflow, and where you publish your own. Each dataset in it is a **listing**: a [dataset](/guide/datasets) with a data card, a licence, a visibility and versions. Each version is pinned to a dataset version by its checksum.

Open it with the **Marketplace** icon in the left rail. A Dataset node's settings also have **Find a dataset in the marketplace**: it opens the Marketplace with that node's qubit count, for [recommendations](#recommended-for-a-dataset-node).

Everything a listing shows is computed from its data when it is published. The counts (downloads, uses, adds) are real and start at 0.

## Browse and search

The filter bar stays at the top while the results scroll.

| control | what it does |
|---|---|
| **Search** | matches the title, summary, domain, task, licence and column names. Every word must match |
| **Task** | classification, regression, clustering, anomaly-detection, time-series, other |
| **Licence** | one of the licences that allow public redistribution (see [Visibility](#visibility)) |
| **Fits *N* qubits** | listings with at most *N* numeric features, one per qubit, as an angle or ZZ encoder takes them |
| **with PCA** | (with a qubit count) drops the feature limit: with PCA any dataset with numeric features fits |
| **Verified** | only listings whose data the platform checked against its published source (the curated catalog) |
| **Sort** | Relevance (matches in the title count most, and curated listings get a small boost), Newest, Most downloaded, Most used |
| Grid / List | the layout |
| **Clear** | removes the search and every filter |

Search runs on the server once you stop typing. Results load 60 at a time as you scroll. The count of matching datasets is shown above them.

Each card shows the title, the publisher, the **Verified** mark when it applies, the task and licence, rows and features, the downloads and uses, and a small chart of the dataset's own distribution: its class balance, or else the histogram of its first numeric column.

### Featured, recent and recommended

With no search or filter, shelves appear above **All datasets**:

- **Featured collections.** Editorial choices, not popularity: each is a list of curated datasets in the editor's order.
- **Recently added.** The 8 newest listings you can see.
- **Recommended for this node.** Only when you opened the Marketplace from a Dataset node whose qubit count is known.

| featured collection | datasets |
|---|---|
| Fits a few qubits | Iris, Banknote Authentication |
| Needs reducing first | Breast Cancer Wisconsin (Diagnostic), Sonar, Ionosphere, Optical Recognition of Handwritten Digits |
| More than two classes | Wine, Palmer Penguins, Iris, Optical Recognition of Handwritten Digits |

### Recommended for a Dataset node

From a Dataset node, the Marketplace knows how many qubits the node's data reaches downstream. **Recommended for this node** lists up to 8 listings that fit that many qubits **without** reducing (at most one numeric feature per qubit).

## A listing

The top of a listing shows its title, **Verified** (hover for when and by what), **Suspended** if it was taken down, and the publisher, licence, task, domain, version and visibility.

| tab | shows |
|---|---|
| **Overview** | the data card: summary, intended use, limitations, known biases, provenance with the source link, the licence (linked to its SPDX page), and the citation in BibTeX with a copy button. **Data card (Markdown)** and **Data card (JSON)** save the card. Beside it, **Compatibility** (below) |
| **Schema** | each column: type, missing values (%), distinct values, and min – max for numbers |
| **Preview** | the first 50 rows; **Show 50 more** loads the next ones |
| **Statistics** | the class balance of the label column; a correlation matrix (Pearson r over the rows with no missing value, for the first 24 numeric columns); a histogram per numeric column, over every row |
| **Versions** | each version with its date, changelog and SHA-256 (with a copy button) |
| **Usage** | real counts: downloads, uses in workflows, adds to datasets; and which of your own workflows use your copy of it |

**Compatibility** is computed from the real columns (the label column is not counted):

| row | means |
|---|---|
| Numeric features | how many numeric columns there are |
| Angle encoder, ZZ feature map | qubits needed: one per feature |
| Amplitude encoder | qubits needed: ⌈log₂ features⌉ |
| With PCA | *fits any count* when there is at least one numeric feature |
| Already split | whether a column called `split`, `fold` or `subset` exists |

Under it, suggestions name the steps the data needs: one-hot encode text columns, impute missing values, reduce more than 8 features with PCA, scale features to angles.

### Use, add, download

| action | does |
|---|---|
| **Use in workflow** | copies the latest version into your workspace's datasets, opens the workflow you were last in, and adds a Dataset node pinned to that version. Wire its `data` output into your workflow. With no workflow in the project, the dataset is only added to your datasets. Counts as a *use* |
| **Add to my datasets** | copies the latest version into your workspace's datasets, with **Open** in the confirmation. Counts as an *add* |
| **Download** | a signed link to the original file, valid for 15 minutes. The confirmation shows the file name, size, licence and the start of its SHA-256, with **Copy checksum**. Counts as a *download* |

A copy's description names the listing, its publisher, licence and version, and it is tagged `marketplace`. Identical bytes are stored only once in your workspace. A listing of your own workspace's dataset is not copied: you get that dataset itself.

## Visibility

| visibility | who can find it |
|---|---|
| **Private** | only you |
| **Org** | everyone in your organisation |
| **Public** | everyone on the platform |

**Public** needs a licence that allows redistribution. The allowed licences are:

`CC0-1.0`, `CC-BY-4.0`, `CC-BY-SA-4.0`, `ODC-By-1.0`, `ODbL-1.0`, `PDDL-1.0`, `MIT`, `Apache-2.0`, `BSD-3-Clause`

Any other licence may be used for a private or organisation listing. On a listing you published, the visibility menu changes it at any time (only you can change it, even when it is shared with your organisation); *Public* is greyed out when its licence is not in the list.

## Publish a dataset

**Publish a dataset** opens four steps. The server enforces every rule shown in them.

1. **Dataset.** One of your workspace's datasets, and a version.
2. **Data card.** Required: **title**, **summary**, **intended use**, **limitations**, **provenance** and **task**. Optional: known biases, domain, label column (for the class balance; otherwise the first label candidate found at upload), source URL, and citation in BibTeX. The dialog says which required fields are still missing.
3. **Licence.** An SPDX identifier, such as `CC-BY-4.0`, or `LicenseRef-…` for your own terms. Suggestions are offered first (`CC-BY-4.0`, `CC0-1.0`, `CC-BY-SA-4.0`, `ODbL-1.0`, `MIT`, `LicenseRef-Proprietary`). Then **Who can find it**: only you, your organisation, or everyone.
4. **Checks.** The server checks the version:

   | check | passes when |
   |---|---|
   | format | the file was read as a table (rows × columns shown) |
   | size | the file is at most `max_publish_mb` (500 MB) |
   | schema | the table has columns |
   | personal data | no column looks like personal data (see below); otherwise a warning |
   | malware and archive scan | always shown as passed: it reports the checks made at upload, and whether ClamAV scanned the file |

   An error blocks publishing. A personal-data warning must be reviewed: tick *I reviewed these columns: they hold no personal data, or I have the right to publish it* before **Publish** is enabled.

The new listing opens when it is published. Its statistics, preview and data card are computed then, and stored with the version.

### A new version

On a listing of your own, **New version** opens the same steps for that listing. The dataset is fixed to the listing's own; pick its version (versions already listed say so). The data card, licence and visibility start from the listing's, and **What changed** is required: it becomes the changelog shown under **Versions**. The checks run again, and the new version becomes the listing's latest.

### Personal-data heuristics

The check flags:

- a column whose **name** suggests personal data: e-mail, phone, mobile, SSN, passport, national ID, tax ID, IBAN, card number, first, last or full name, surname, address, street, postcode, zip code, birth or date of birth, IP address, patient name;
- a text column where, among its first 500 values, at least 2 (and at least 1 in 50) look like an **e-mail address**, a **phone number**, a **US social security number**, an **IPv4 address** or an **IBAN**;
- a text column with at least 2 values that pass the Luhn check of **payment card numbers**.

Each finding names the column and the reason, with up to 3 examples, most of their characters masked. These are heuristics: a finding is a question for you, not a verdict, and no finding does not prove the data holds none.

## Reports and takedown

On a listing that is not yours, **Report** asks what is wrong (at least 10 characters): personal data, a licence problem, copied or harmful content. The listing stays unchanged until a platform admin reviews the report.

Qaulium AI staff review reports. For an open report, staff can add notes (kept with the decision) and:

- **Take down**: the listing is suspended. It no longer appears in search, and only its publisher and platform admins can open it, marked *Suspended*.
- **Dismiss**: the listing stays as it is.

An actioned report on a suspended listing offers **Restore listing**, which publishes it again.

## The curated catalog

The platform ships a small catalog of public datasets in `templates/datasets`: one folder per dataset, with `data.csv` and its `card.json`. They are listed as **Qaulium Studio (curated)**, public, and **Verified**: each file's checksum matches its card, checked against the published source, and it passed the publishing checks. Datasets you publish pass the same checks but are not marked Verified.

| dataset | licence | domain | rows | numeric features | label |
|---|---|---|---|---|---|
| Banknote Authentication | CC-BY-4.0 | security | 1,372 | 4 | `class` |
| Breast Cancer Wisconsin (Diagnostic) | CC-BY-4.0 | medicine | 569 | 30 | `diagnosis` |
| Ionosphere | CC-BY-4.0 | physics | 351 | 34 | `radar_return` |
| Iris | CC-BY-4.0 | biology | 150 | 4 | `species` |
| Optical Recognition of Handwritten Digits | CC-BY-4.0 | vision | 5,620 | 64 | `digit` |
| Palmer Penguins | CC0-1.0 | biology | 344 | 5 (plus 2 text columns) | `species` |
| Connectionist Bench (Sonar, Mines vs. Rocks) | CC-BY-4.0 | physics | 208 | 60 | `object` |
| Wine | CC-BY-4.0 | chemistry | 178 | 13 | `cultivar` |

All eight are classification datasets. Each card states its source, provenance, limitations, known biases and citation.

The catalog is synced when the API starts, in the background:

- Each `data.csv` is checked against the SHA-256 in its card. A file that does not match is skipped, and the server logs why.
- A dataset already listed with the same checksum is left alone, so the sync can run any number of times. Changed data becomes a new version of the same listing.

The Diabetes dataset is deliberately **not** in the catalog: it is distributed inside scikit-learn, but its original source states no licence, so its licence is unclear.

## API

| | |
|---|---|
| `GET /v1/marketplace` | search: `q`, `task`, `domain`, `license`, `format`, `publisher`, `verified`, `min_rows`, `max_rows`, `max_bytes`, `max_features`, `fits_qubits`, `with_pca`, `sort` (`relevance`, `newest`, `downloads`, `uses`), `limit`, `offset` |
| `GET /v1/marketplace/meta` | tasks, licences, featured collections, whether you are an admin |
| `GET /v1/marketplace/recommended?qubits=&task=` | for a Dataset node |
| `GET /v1/marketplace/{id}` | the listing, its versions, statistics and data card |
| `GET /v1/marketplace/{id}/rows?version=&offset=&limit=` | a page of rows (at most 500) |
| `GET /v1/marketplace/{id}/card.md?version=` | the data card as Markdown |
| `GET /v1/marketplace/{id}/usage` | counts, and your workflows that use it |
| `POST /v1/marketplace/{id}/add` | `{version?, use?}`: a copy in your workspace |
| `POST /v1/marketplace/{id}/download` | `{version?}`: a signed URL, with the SHA-256 |
| `POST /v1/marketplace/{id}/report` | `{reason}` |
| `PATCH /v1/marketplace/{id}` | `{visibility}` (your own listings) |
| `POST /v1/marketplace/checks` | `{dataset_id, version}`: what publishing would check |
| `POST /v1/marketplace` | publish: the card, `{dataset_id, version, visibility, pii_reviewed?, listing_id?, changelog?}`. With `listing_id`, a new version of your listing |
| `GET /v1/marketplace/admin/reports?status=` | platform admins |
| `POST /v1/marketplace/admin/reports/{id}` | `{action: dismiss \| takedown \| restore, notes?}` |

A listing you may not see answers 404.
