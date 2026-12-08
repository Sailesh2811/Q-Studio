"""Process-wide switches of the extension platform, set once at start-up.

``safe_mode``: start with every extension inactive (``python -m qstudio_api.desktop --safe-mode``, which the
desktop shell passes when the person chooses Start in Safe Mode). Nothing is changed on disk: leaving Safe
Mode brings everything back as it was.
"""

from __future__ import annotations

safe_mode = False
