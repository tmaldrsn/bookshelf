"""Run with: uv run python -m unittest"""

import os
import tempfile

# Importing app.main opens the library, so point it away from the real one before any test does that.
_data = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ["BOOKSHELF_DATA_DIR"] = _data.name
