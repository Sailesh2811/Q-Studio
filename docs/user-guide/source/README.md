# User guide sources

`../Qaulium-Studio-User-Guide.pdf` is built from these files. To rebuild it after the interface changes:

1. Start the desktop server with an empty profile (a scratch `HOME`, so the screenshots show clean names):
   `HOME=<scratch> uv run python -m qstudio_api.desktop --port 52100 --static frontend/dist`
2. From this folder, with `node_modules` linked to `frontend/node_modules` (Playwright and the bundled fonts):
   `node capture.mjs` (screenshots and marker positions into `final/`)
3. `python3 build_guide.py && node render.mjs && uv run --no-project --with pypdf python merge.py`
4. Check that the page numbers in the contents still match (`pdftotext`), then copy `guide.pdf` up one folder.
