# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Run every knowledge-base generator in data/, in the one order that works.

The advisories are written by hand and then put through the generators below,
each of which rewrites backend/kb/advisories.json (and some pesticides.json or
homemade.json) in place:

  1. verify_doses.py       chemical rungs against the CIB&RC register
  2. organic_options.py    registered bio-pesticides and neem products
  3. homemade_options.py   preparations made at home, with their sources
  4. organic_practices.py  sourced field steps and natural control
  5. who_hazard.py         the WHO hazard class of every chemical product

Each is re-runnable on its own output, and this file is how the KB is
regenerated. backend/tests/test_kb_generators.py runs it on a copy of the
committed KB, twice, and fails if anything changes: a generator that is not
idempotent, or a hand edit to a generated part of the KB that the next run
would silently undo.

    .venv/bin/python data/build_kb.py
"""

from __future__ import annotations

import contextlib
import importlib
import io
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ORDER = ("verify_doses", "organic_options", "homemade_options", "organic_practices", "who_hazard")


def build(kb_dir: Path | None = None, quiet: bool = False) -> None:
    """Run the generators on `kb_dir` (the committed KB by default)."""
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    argv = sys.argv
    sys.argv = [argv[0]]  # verify_doses reads --fetch from the command line; a build never fetches
    try:
        for name in ORDER:
            mod = importlib.import_module(name)
            if kb_dir is not None:
                mod.KB = Path(kb_dir)
            out = io.StringIO() if quiet else sys.stdout
            if not quiet:
                print(f"{name}: ", end="", flush=True)
            with contextlib.redirect_stdout(out):
                mod.main()
    finally:
        sys.argv = argv


if __name__ == "__main__":
    build()
