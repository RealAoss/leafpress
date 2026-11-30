"""Entry point for the packaged app (PyInstaller runs this as __main__)."""
import sys

from leafpress.app import main

if __name__ == "__main__":
    sys.exit(main())
