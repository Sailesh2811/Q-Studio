"""Compile the Build Factory's hot modules with mypyc.

The *source of truth* is ``backend/qstudio_build/qstudio_build``. At build time
the modules below are copied into ``qstudio_build_native`` (imports of the
shared public types are rewritten to come from ``qstudio_build.types`` so both
implementations return the same classes) and compiled to C extensions. Nothing
here is hand-maintained Python, so the two implementations cannot drift.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

from setuptools import setup

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "qstudio_build" / "qstudio_build"
PKG = HERE / "qstudio_build_native"
COMPILED = ["canonical", "expand", "dag", "stages", "routing", "migrate", "factory"]

PKG.mkdir(exist_ok=True)
for name in COMPILED:
    text = (SOURCE / f"{name}.py").read_text()
    text = re.sub(r"^from \.types import", "from qstudio_build.types import", text, flags=re.M)
    (PKG / f"{name}.py").write_text("# GENERATED from qstudio_build at build time — do not edit.\n" + text)
shutil.copyfile(HERE / "native_init.py", PKG / "__init__.py")

# Type information for the sibling workspace packages comes from their sources.
os.environ["MYPYPATH"] = os.pathsep.join(str(HERE.parent / d) for d in ("qstudio_nodes", "qstudio_build"))

from mypyc.build import mypycify  # noqa: E402

setup(
    packages=["qstudio_build_native"],
    ext_modules=mypycify(
        ["--ignore-missing-imports", *(str(PKG / f"{name}.py") for name in COMPILED)],
        opt_level="3",
    ),
)
