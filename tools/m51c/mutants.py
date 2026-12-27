"""Take away one condition of storage/reuse.py at a time. A test must notice each time.

    cd backend && .venv/Scripts/python.exe ../tools/m51c/mutants.py

Works on a copy of src and tests in a new temporary directory. Needs compose.test.yaml.
"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[2] / "backend"
MUTANTS = {
    "text not compared": ("elif anchor.original != position.original:", "elif False:"),
    "meaning not compared": ("elif anchor.content != content(position.row):", "elif False:"),
    "adapter not compared": ("elif anchor.adapter != name_of(adapter):", "elif False:"),
    "arrival not compared": ("elif anchor.received_at > received_at:", "elif False:"),
    "conflicts not left alone": ("elif claims[at] > 1:", "elif False:"),
    "own response allowed": ("elif anchor.receipt_id == receipt_id:", "elif False:"),
    "repeated names not seen": ("if has_repeated_names(body):\n            kept",
                                "if False:\n            kept"),
    "numbers like texts": ("case JsonNumber() | JsonConstant():", "case JsonConstant():"),
    "frame left out": ("whole, item.around]", "whole, None]"),
    "the mode decides again": ("if plan is not None:",
                               "if plan is not None and mode is not Mode.OFF:"),
}  # fmt: skip


def main() -> int:
    survivors = 0
    with tempfile.TemporaryDirectory() as folder:
        copy = Path(folder) / "backend"
        for part in ("src", "tests"):
            shutil.copytree(HERE / part, copy / part, ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("pyproject.toml", "alembic.ini"):
            shutil.copy(HERE / name, copy)
        target = copy / "src/tenerife/storage/reuse.py"
        right = target.read_text("utf-8")
        env = os.environ | {"PYTHONPATH": str(copy / "src"), "PYTHONUTF8": "1"}
        for name, (old, new) in ({"unchanged": ("", "")} | MUTANTS).items():
            assert not old or right.count(old) == 1, name
            target.write_text(right.replace(old, new) if old else right, "utf-8")
            done = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", "-x", "-m", "db", "tests/test_reuse_db.py"],
                cwd=copy, env=env, capture_output=True, text=True, encoding="utf-8",
            )  # fmt: skip
            failed = [x[7:120] for x in done.stdout.splitlines() if x.startswith("FAILED")]
            survivors += (done.returncode == 0) is (name != "unchanged")
            print(f"{name}: {failed[0] if failed else 'all tests pass'}", flush=True)
    return survivors


if __name__ == "__main__":
    sys.exit(main())
