# Datasets

> **Status: Shipped.** Limit: uploads are **not malware-scanned** on hosted Studio (ClamAV scanning is not in this release). Upload sizes and storage are limited by your plan ([limits](/reference/limits)).

A **dataset** is a named file of data in your workspace. Each upload of new bytes becomes a new, immutable **version**; workflows pin a version (`ds_…@3`), so the same graph always reads the same data.

Open **Datasets** in the left rail. Click **Upload** or drop files on the panel.

## Formats

| format | extensions | read as |
|---|---|---|
| CSV, TSV | `.csv`, `.tsv` | a table, types inferred |
| JSON | `.json` (an array of rows, or an object of equal-length columns), `.jsonl` / `.ndjson` | a table |
| Parquet, Arrow/Feather | `.parquet`, `.feather`, `.arrow` | a table, types kept |
| NumPy | `.npy`, `.npz` | arrays become columns: `X` of shape n×k becomes `X_0 … X_{k-1}` |
| HDF5 | `.h5`, `.hdf5` | every dataset in the file becomes a column (or columns) |
| Images | `.png`, `.jpg`, or a `.zip` of them | one row per image: `pixels` (flattened, uint8), `height`, `width`, `channels`; in a zip, `label` is the image's folder |

**Refused**, whatever the file is called: Python pickle (`.pkl`, `.pickle`, `.pt`, `.joblib` …, and pickle bytes under any name), NumPy arrays of Python objects, and anything whose contents don't match its extension.

## What happens on upload

1. **Checksum.** Your browser (or the CLI) computes the file's SHA-256 and sends the file in parts. If the connection drops, uploading the same file again continues from the parts the server already has. The server checks the SHA-256 of the bytes it received and discards the upload if they differ.
2. **Security checks.** Nothing you upload is executed or imported.
   - The bytes must match the format; pickle is refused.
   - Archives are checked entry by entry before anything is unpacked: number of entries, size, compression ratio (bomb protection), no nested archives, no links, no paths outside the archive, no encryption.
   - HDF5 files may not link to other files or use filter plugins.
   - Images have a pixel limit.
3. **Malware scan:** not in this release. Uploads get the built-in checks above only (the version shows *Built-in only*): upload only files you trust.
4. **Statistics.** The server reads the file into a table and computes, over every row:
   - rows, columns, types and missing values;
   - for numbers: min, max, mean, standard deviation, quartiles and a histogram;
   - for text: the most frequent values;
   - for a label column: the class balance.

   Nothing is sampled.

## The Dataset node

The **Dataset** node (palette → *Data*) brings a dataset version into a workflow. You can also:
- drag a dataset from the Datasets panel onto the canvas;
- drop a file on the canvas: it is uploaded, then placed as a Dataset node.

In its settings:

| setting | what it does |
|---|---|
| dataset, version | Which data. Pick a version number to pin it, or **latest**: resolved to the newest version each time the graph is built. |
| label column | The target. Rows without a label are dropped (the node reports how many). |
| features | The input columns. The header shows how many features they make: a number is 1, an array (e.g. image pixels) is its length. Text needs One-hot encoding. |
| split | Train / validation / test shares, which must add up to 1. **Stratified** keeps each class's share in every split. The **seed** fixes which rows go where. |
| shuffle seed, subsample | Row order inside each split, and an optional seeded subset of rows. |

Its `data` output is a **Table**: the three splits, passed **by reference**. The rows stay in storage; the edge carries a descriptor that names:
- the version by checksum;
- the split;
- every preprocessing step.

Any later stage rebuilds exactly the same rows from it. Before a graph is built, the server pins every Dataset node to a concrete version and checksum, so the same graph always sees the same rows and the same IR hash. A changed file is a new version, and so a new hash.

A Table connects only over classical dataflow. Wiring it into qubits, a gate slot or an oracle is refused, with the reason.

## Preprocessing

Every preprocessing node takes a Table and gives one. It **fits on the training split only** and applies what it fitted to all three splits, so nothing about validation or test rows leaks into training. What it fitted is recorded in the Table, so a trained model replays the same transform on new data. Each node also outputs `stats`: its features on the training split, before and after.

| node | what it does |
|---|---|
| <span id="standardize">Standardize</span> | zero mean, unit variance (training mean and standard deviation) |
| <span id="minmax-angle">Scale to angles</span> | maps features onto `[lo, hi]` (default `[0, π]`) for angle encoding, using the training minimum and maximum; validation and test values outside are clipped |
| <span id="pca">PCA</span> | reduces numeric features to *n* principal components fitted on the training split, so the data fits *n* qubits; reports the variance kept |
| <span id="select-features">Select features</span> | keeps the named feature columns |
| <span id="one-hot">One-hot encode</span> | one 0/1 feature per category seen in training; unseen categories become all zeros |
| <span id="impute">Impute missing values</span> | fills with the training mean, median or most frequent value, or a constant; or drops rows with missing values |
| <span id="balance">Balance classes</span> | resamples the **training split only** to equal class counts (seeded over- or under-sampling); validation and test keep their real balance |

**The fit check.** The data must fit the model it feeds. A VQC with *n* = 4 encodes exactly 4 features. If a Table gives 30, the graph does not build: the Problems panel says "gives 30 features; VQC (n=4) encodes 4 features" and offers the fixes as buttons:
- **Insert PCA → 4**;
- **Insert Select features**;
- **Set n to 30**.

Text columns that aren't encoded yet are named, with **Insert One-hot**. Nothing is ever truncated or padded silently.

## Versions and storage

- Uploading bytes the dataset already has returns the existing version ("Already stored: no new bytes").
- Changed bytes become the next version.
- The same file in two datasets is stored once.
- Each version is stored twice: as you uploaded it, and as Parquet for fast reading. Both count towards your storage.

Your plan sets the largest single upload and a hard storage limit (*Plans and perks*). Storage above the plan's quota is charged in Batteries each month; at the hard limit, new uploads are refused with the numbers.

## Downloading and deleting

**Download** gives the original file, and **Parquet** gives the table form. Either way you get a link that is signed and expires after 15 minutes.

**Delete** removes every version. If saved workflows use the dataset, you are shown which ones first.

## Sweeping the data

**Run → Sweep the data** runs the whole workflow once per dataset version × split seed (at most 50 runs). Each run has its own artifacts, and the table compares their numeric results: accuracies, losses, values.

Unlike a circuit sweep, which re-binds one stage's angles, changing the data changes every stage after it, so each point is a full run. The API is `POST /runs/data-sweep {graph, node, versions, seeds}`, then `GET /runs/data-sweep/{id}?node=`.

## Deployed instances

A workflow with a Dataset node is deployed pinned to its version's checksum. Each request may choose other data for that node, in `inputs`:

```json
{"inputs": {"d": {"dataset": "ds_…@3"}}}
{"inputs": {"d": {"rows": [{"a": 1.2, "b": 0.4, "y": "pos"}, …]}}}
```

- **`dataset`** is a stored version of the same workspace (`@latest` works too).
- **`rows`** is inline data: up to 256 KB of JSON, with the columns the node expects.
- The node's split and subsample can be set the same way.

`GET /v1/schema` documents both. An instance reads only its own workspace's datasets. Each job's answer includes `artifact_ids`: the job's results, plots, code and report, saved as artifacts with the instance named in their lineage.

## From the terminal

To follow along without a file of your own, write a small CSV first:

<!-- doctest: offline -->
```bash
printf 'sepal_length,sepal_width,species\n5.1,3.5,setosa\n7.0,3.2,versicolor\n6.3,3.3,virginica\n' > iris.csv
```

<!-- doctest: offline -->
```bash
qstudio dataset upload iris.csv --name iris --tag tabular   # resumable: re-run it after an interruption
qstudio dataset list
qstudio dataset pull iris@1 --out iris-copy.csv             # the original file (checksum verified)
qstudio dataset pull iris --parquet                         # the latest version as Parquet
```

## API

| | |
|---|---|
| `POST /v1/uploads` | `{filename, size, sha256}` → an upload session with `chunk_bytes` |
| `PUT /v1/uploads/{id}/parts/{n}` | raw bytes of part *n* (any order; resend any part) |
| `GET /v1/uploads/{id}` | parts received so far |
| `POST /v1/uploads/{id}/complete` | `{name}` or `{dataset_id}` → the new (or existing) version |
| `GET /v1/datasets`, `/v1/datasets/{id}`, `/v1/datasets/{id}/versions` | |
| `GET /v1/datasets/{id}/versions/{v}` | metadata and statistics (`v`: a number or `latest`) |
| `GET …/versions/{v}/rows?offset=&limit=` | a page of rows |
| `GET …/versions/{v}/balance?label=` | class counts of a column |
| `GET …/versions/{v}/download?form=original\|parquet` | a signed URL |

Every route is limited to your workspace. Another workspace's datasets answer 404, even if you know their ids.
