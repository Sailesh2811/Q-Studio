"""Regenerate the Python copy of the VS Code API support table from the Node host's own table.

The host (`vscode-host/lib/vscode/support.js`) is the source of truth; the backend keeps an identical copy in
`backend/qstudio_ext/qstudio_ext/vsx/support_table.py` (a test asserts they match).

Run:    uv run python scripts/regen_vsx_support_table.py [--check]
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRINTER = ROOT / "vscode-host" / "test" / "print-support.js"
TARGET = ROOT / "backend" / "qstudio_ext" / "qstudio_ext" / "vsx" / "support_table.py"
MARK = "SUPPORTED_API: dict[str, str] = {\n"


def main(argv: list[str]) -> int:
    node = shutil.which("node")
    if node is None:
        print("regen_vsx_support_table: node is not on PATH", file=sys.stderr)
        return 2
    table = json.loads(subprocess.run([node, str(PRINTER)], capture_output=True, text=True, check=True).stdout)
    text = TARGET.read_text(encoding="utf-8")
    crlf = "\r\n" in text
    text = text.replace("\r\n", "\n")
    head = text[: text.index(MARK) + len(MARK)]
    new = head + "".join(f'    "{k}": "{v}",\n' for k, v in sorted(table.items())) + "}\n"
    if "--check" in argv:
        if new != text:
            print(f"{TARGET.relative_to(ROOT)} is stale: run scripts/regen_vsx_support_table.py")
            return 1
        print(f"support table current ({len(table)} members)")
        return 0
    TARGET.write_text(new.replace("\n", "\r\n") if crlf else new, encoding="utf-8", newline="")
    print(f"wrote {len(table)} members to {TARGET.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
