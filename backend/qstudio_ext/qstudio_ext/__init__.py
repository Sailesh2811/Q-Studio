"""Qaulium Studio's extension platform (docs/extensions/).

* ``semver``: versions and ranges (``^1.2``, ``~1.2.3``, ``>=1 <2``, ``1.x``, ``a || b``);
* ``manifest``: ``extension.json``, checked top level by schema and each contribution on its own;
* ``package``: the ``.qext`` file: a deterministic zip with a content manifest and a signature;
* ``trust``: the publisher keys this build accepts;
* ``store``: installed extensions, crash-safe install/update/rollback/uninstall, one at a time;
* ``service`` and ``host``: each extension's Python code in its own process, supervised.
"""

from __future__ import annotations

#: The Studio version extensions declare compatibility with (engines.qaulium-studio).
STUDIO_VERSION = "0.9.0-beta.1"
#: The extension SDK's contract version (engines.qaulium-sdk).
SDK_VERSION = "0.2.0"
