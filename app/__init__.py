from pathlib import Path

from dotenv import load_dotenv

# Here and not in each command, so that all of them use the same library: app.db reads BOOKSHELF_DATA_DIR on import.
load_dotenv(Path(__file__).resolve().parent.parent / ".env")
