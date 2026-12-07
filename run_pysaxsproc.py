#!/usr/bin/env python3
"""Launch pySAXSproc without installing the package.

    python run_pysaxsproc.py [image_file]

Puts ``src/`` on the import path first, so this works straight out of a
checked-out folder.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))

if __name__ == "__main__":
    # Imported here, not at module level: parallel conversion's worker
    # processes re-import this file (Windows "spawn"), and they need the
    # sys.path line above but not Qt.
    from pysaxsproc.app import main

    raise SystemExit(main())
