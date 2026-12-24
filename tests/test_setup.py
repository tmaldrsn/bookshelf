"""The commands from the README, run as a person would: a .env file and nothing set in the shell."""

import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "app"


class CommandTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        shutil.copytree(APP, self.root / "app", ignore=shutil.ignore_patterns("static", "__pycache__"))
        self.library = self.root / "my library"
        (self.root / ".env").write_text(f"BOOKSHELF_DATA_DIR={self.library}\nBOOKSHELF_BACKUP_DIR=\n")
        (self.root / "books.csv").write_text("title\nEmma\nDracula\n")

    def run_app(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith("BOOKSHELF_")}
        return subprocess.run([sys.executable, "-m", *args], cwd=self.root, env=env, capture_output=True, text=True)

    def test_import_goes_to_the_library_from_env(self):
        done = self.run_app("app.importer", "books.csv")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse((self.root / "data").exists())
        with sqlite3.connect(self.library / "bookshelf.db") as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM books").fetchone()[0], 2)
        conn.close()



if __name__ == "__main__":
    unittest.main()


if __name__ == "__main__":
    unittest.main()
