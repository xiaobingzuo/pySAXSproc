"""Run with ``python -m pysaxsproc``."""

# Guarded: parallel conversion starts worker processes, and on Windows each
# one re-imports the main module -- unguarded, every worker would open a GUI.
if __name__ == "__main__":
    from .app import main

    raise SystemExit(main())
