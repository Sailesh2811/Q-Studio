"""Uploaded files to one Arrow table each.

Every supported format becomes a ``pyarrow.Table`` so that statistics,
preview, splits and the runner all read one representation (stored once as
Parquet next to the original bytes). Readers never execute anything:
NumPy loads with ``allow_pickle=False``; HDF5 refuses external links,
external storage, virtual datasets and filters outside HDF5's built-in set
(so no filter plugin is ever loaded); images decode as PNG or JPEG only,
under Pillow's decompression-bomb guard.

Arrays become columns: a 2-D array ``X`` (n × k) gives ``X_0 … X_{k-1}``, a
1-D array gives one column, higher ranks give a list column of the
flattened values plus the shape in the schema metadata. An image becomes a
row with ``pixels`` (flattened uint8), ``height``, ``width``, ``channels``
and, in a folder archive, ``label`` (its subfolder) and ``path``.
"""

from __future__ import annotations

import io
import json
import qstudio_config
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.feather as feather
import pyarrow.json as pajson
import pyarrow.parquet as pq

from .security import IMAGE_EXT, UploadRejected, ZipLimits, _ignorable, check_zip, read_entry

#: A plain JSON array is parsed whole; above this, upload JSON Lines instead.
JSON_ARRAY_MAX = int(qstudio_config.environ.get("QSTUDIO_JSON_ARRAY_MAX_BYTES", str(256 * 1024**2)))
#: Largest single HDF5 dataset read into a table.
HDF5_DATASET_MAX = int(qstudio_config.environ.get("QSTUDIO_HDF5_DATASET_MAX_BYTES", str(2 * 1024**3)))
IMAGE_MAX_PIXELS = int(qstudio_config.environ.get("QSTUDIO_IMAGE_MAX_PIXELS", str(50_000_000)))


def read(path: Path, fmt: str, filename: str = "") -> pa.Table:
    try:
        table = _READERS[fmt](path)
    except UploadRejected:
        raise
    except (pa.ArrowInvalid, pa.ArrowTypeError, ValueError, OSError, KeyError, TypeError) as exc:
        raise UploadRejected(f"{filename or path.name}: could not read it as {fmt.upper()}: {exc}") from exc
    if table.num_columns == 0:
        raise UploadRejected(f"{filename or path.name} has no columns.")
    return table


def _csv(path: Path, delimiter: str = ",") -> pa.Table:
    return pacsv.read_csv(path, parse_options=pacsv.ParseOptions(delimiter=delimiter))


def _json(path: Path) -> pa.Table:
    if path.stat().st_size > JSON_ARRAY_MAX:
        raise UploadRejected(f"a JSON array above {JSON_ARRAY_MAX // 1024**2} MB is too large to parse whole; upload JSON Lines (.jsonl) instead.")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(data, dict):
        # {"col": [...], ...} (columnar) or one record.
        if data and all(isinstance(v, list) for v in data.values()):
            return pa.table(data)
        data = [data]
    if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
        raise UploadRejected("a JSON dataset must be an array of objects (rows) or an object of equal-length arrays (columns).")
    return pa.Table.from_pylist(data)


def _jsonl(path: Path) -> pa.Table:
    return pajson.read_json(path)


def _parquet(path: Path) -> pa.Table:
    return pq.read_table(path)


def _arrow(path: Path) -> pa.Table:
    return feather.read_table(path)


def arrays_to_table(arrays: dict[str, np.ndarray]) -> pa.Table:
    """Equal-length arrays as columns (see the module docstring)."""
    if not arrays:
        raise UploadRejected("the file holds no arrays.")
    lengths = {name: (a.shape[0] if a.ndim else 1) for name, a in arrays.items()}
    if len(set(lengths.values())) > 1:
        raise UploadRejected(f"arrays must have the same number of rows to form one table; found {lengths}.")
    cols: dict[str, Any] = {}
    shapes: dict[str, list[int]] = {}
    for name, a in arrays.items():
        if a.dtype.kind not in "biufUSM?":
            raise UploadRejected(f"array {name!r} has dtype {a.dtype}; only numeric, boolean, string and datetime arrays are accepted.")
        if a.dtype.kind == "S":
            a = a.astype(str)
        if a.ndim == 0:
            cols[name] = [a.item()]
        elif a.ndim == 1:
            cols[name] = a
        elif a.ndim == 2:
            for j in range(a.shape[1]):
                cols[f"{name}_{j}"] = np.ascontiguousarray(a[:, j])
        else:
            flat = a.reshape(a.shape[0], -1)
            cols[name] = pa.FixedSizeListArray.from_arrays(pa.array(flat.ravel()), flat.shape[1])
            shapes[name] = list(a.shape[1:])
    table = pa.table(cols)
    if shapes:
        table = table.replace_schema_metadata({b"qstudio.shapes": json.dumps(shapes).encode()})
    return table


def _npy(path: Path) -> pa.Table:
    try:
        a = np.load(path, allow_pickle=False)
    except ValueError as exc:
        raise UploadRejected(f"this .npy holds Python objects, which would need pickle to load; refused ({exc}).") from exc
    if a.dtype.names:
        return arrays_to_table({n: a[n] for n in a.dtype.names})
    return arrays_to_table({"value" if a.ndim == 1 else "x": a})


def _npz(path: Path) -> pa.Table:
    check_zip(path, allowed={".npy"})
    try:
        with np.load(path, allow_pickle=False) as z:
            arrays = {k: z[k] for k in z.files}
    except ValueError as exc:
        raise UploadRejected(f"an array in this .npz holds Python objects, which would need pickle to load; refused ({exc}).") from exc
    return arrays_to_table(arrays)


#: HDF5's built-in filters; anything else would load a plugin.
_H5_FILTERS = {1, 2, 3, 4, 5, 6, 32000}  # deflate, shuffle, fletcher32, szip, nbit, scaleoffset, lzf


def _hdf5(path: Path) -> pa.Table:
    import h5py

    arrays: dict[str, np.ndarray] = {}
    with h5py.File(path, "r") as f:
        names: list[str] = []

        links: list[tuple[str, str]] = []

        def visit(name: str) -> None:
            # Only record here: an exception raised inside h5py's callback is mangled.
            link = f.get(name, getlink=True)
            if isinstance(link, h5py.ExternalLink):
                links.append((name, "an external link to another file"))
            elif isinstance(link, h5py.SoftLink):
                links.append((name, "a soft link"))
            elif isinstance(f.get(name), h5py.Dataset):
                names.append(name)

        # visit_links sees every link, including ones plain visit() would follow or skip.
        f.visit_links(visit)
        if links:
            raise UploadRejected(f"HDF5 entry {links[0][0]!r} is {links[0][1]}; links are refused.")
        for name in names:
            d = f[name]
            if d.is_virtual:
                raise UploadRejected(f"HDF5 dataset {name!r} is virtual (it maps other files); refused.")
            if d.external:
                raise UploadRejected(f"HDF5 dataset {name!r} stores its data in external files; refused.")
            plist = d.id.get_create_plist()
            filters = {int(plist.get_filter(i)[0]) for i in range(plist.get_nfilters())}
            unknown = filters - _H5_FILTERS
            if unknown:
                raise UploadRejected(f"HDF5 dataset {name!r} uses filter(s) {sorted(unknown)} outside HDF5's built-in set; refused (no plugins are loaded).")
            if d.dtype.kind not in "biufSU?":
                raise UploadRejected(f"HDF5 dataset {name!r} has dtype {d.dtype}; only numeric, boolean and string data is accepted.")
            if d.size * d.dtype.itemsize > HDF5_DATASET_MAX:
                raise UploadRejected(f"HDF5 dataset {name!r} is {d.size * d.dtype.itemsize} bytes; the limit is {HDF5_DATASET_MAX}.")
            arrays[name.replace("/", ".")] = d[()]
    return arrays_to_table(arrays)


def _image_array(data: bytes, name: str) -> np.ndarray:
    from PIL import Image

    # The size is checked from the header before any pixel is decoded. PIL's process-wide
    # Image.MAX_IMAGE_PIXELS is left alone: setting it here capped every later image in the process
    # (a simulation's PNG/GIF export after an upload, or another test).
    try:
        with Image.open(io.BytesIO(data), formats=["PNG", "JPEG"]) as im:
            if im.width * im.height > IMAGE_MAX_PIXELS:
                raise Image.DecompressionBombError(f"{im.width * im.height} pixels")
            im.load()
            if im.mode not in ("L", "RGB"):
                # Grey stays one channel; palette, alpha and CMYK become RGB.
                im = im.convert("L" if im.getbands()[0] in ("L", "I", "1") else "RGB")
            return np.asarray(im, dtype=np.uint8)
    except Image.DecompressionBombError as exc:
        raise UploadRejected(f"image {name!r} is larger than {IMAGE_MAX_PIXELS} pixels (a decompression bomb?); refused.") from exc
    except OSError as exc:
        raise UploadRejected(f"image {name!r} is not a readable PNG or JPEG: {exc}") from exc


def _images_table(images: list[tuple[str, str | None, np.ndarray]]) -> pa.Table:
    rows: dict[str, list[Any]] = {"path": [], "label": [], "height": [], "width": [], "channels": [], "pixels": []}
    for path, label, a in images:
        rows["path"].append(path)
        rows["label"].append(label)
        rows["height"].append(int(a.shape[0]))
        rows["width"].append(int(a.shape[1]))
        rows["channels"].append(1 if a.ndim == 2 else int(a.shape[2]))
        rows["pixels"].append(a.ravel())
    pixels = pa.array(rows.pop("pixels"), type=pa.list_(pa.uint8()))
    table = pa.table({**rows, "pixels": pixels})
    if all(label is None for label in table.column("label").to_pylist()):
        table = table.drop(["label"])
    return table


def _image(path: Path) -> pa.Table:
    return _images_table([(path.name, None, _image_array(path.read_bytes(), path.name))])


def _image_folder(path: Path) -> pa.Table:
    limits = ZipLimits()
    infos = check_zip(path, limits, allowed=IMAGE_EXT)
    images: list[tuple[str, str | None, np.ndarray]] = []
    with zipfile.ZipFile(path) as zf:
        for info in sorted(infos, key=lambda i: i.filename):
            if _ignorable(info.filename):
                continue
            parts = PurePosixPath(info.filename).parts
            label = parts[-2] if len(parts) >= 2 else None
            images.append((info.filename, label, _image_array(read_entry(zf, info, limits), info.filename)))
    if not images:
        raise UploadRejected("the archive holds no PNG or JPEG images.")
    return _images_table(images)


_READERS = {
    "csv": _csv,
    "tsv": lambda p: _csv(p, "\t"),
    "json": _json,
    "jsonl": _jsonl,
    "parquet": _parquet,
    "arrow": _arrow,
    "npy": _npy,
    "npz": _npz,
    "hdf5": _hdf5,
    "png": _image,
    "jpeg": _image,
    "images": _image_folder,
}
