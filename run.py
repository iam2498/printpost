"""PyInstaller entry point for PrintPost."""
from __future__ import annotations

import sys
from printpost.app import main

if __name__ == "__main__":
    sys.exit(main())
