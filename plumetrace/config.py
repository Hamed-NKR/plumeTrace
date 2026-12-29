"""Paths and the configuration files.

The case is read from ``config/site.toml``: the site, its sources, the
scenarios, the objectives and the stations. Everything else a step needs that
is a choice rather than physics sits in one file per topic beside it, for
example ``config/aermod.toml`` or ``config/calpuff.toml``, and is read with
``load("aermod")``. Physical constants and unit conversions stay in
``units.py``.

Folders whose names start with an underscore hold downloads, executables and
bulky model output. They are not tracked and are rebuilt by the fetch and run
steps.
"""

from __future__ import annotations

import contextlib
import csv
import io
import os
import time
import tomllib
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
CONFIG = CONFIG_DIR / "site.toml"
INVENTORY = ROOT / "inventory"
RESULTS = ROOT / "results"
FIGURES = ROOT / "figures"
MET = ROOT / "met"
MODELS = ROOT / "models"
TOOLS = ROOT / "_tools"
RAW = ROOT / "_raw"
WORK = ROOT / "_work"


class DataError(ValueError):
    """Input data that cannot be used, such as a station file with a stamp that occurs twice."""


@lru_cache(maxsize=None)
def load(name: str) -> dict:
    """One configuration file, ``config/<name>.toml``, as a dictionary.

    Files are read once per run and cached, so every module sees the same
    values. A missing file is an error rather than an empty default, so that a
    setting can never fall back silently to a value written in the code.
    """
    path = CONFIG_DIR / f"{name}.toml"
    with path.open("rb") as handle:
        return tomllib.load(handle)


def site() -> dict:
    """The case definition, ``config/site.toml``, as a dictionary."""
    return load("site")


def write_whole(path: Path, content: bytes) -> None:
    """Write a file in one step, so that an interrupt leaves the old file or the new one and never a part.

    The content goes to a second file in the same folder, which then takes the
    place of the first. While another program holds either file, that is
    tried again for the time set in ``[placement]`` of ``config/runs.toml``.
    """
    placement = load("runs")["placement"]
    partial = path.with_name(f"{path.name}.{os.getpid()}.partial")  # its own for each program that writes here
    try:
        partial.write_bytes(content)
        for left in reversed(range(placement["attempts"])):
            try:
                partial.replace(path)
                return
            except PermissionError:
                if not left:
                    raise
                time.sleep(placement["wait_s"])
    except BaseException:  # an interrupt from the keyboard as well
        with contextlib.suppress(OSError):  # the first error is the one to report
            partial.unlink()
        raise


def keep_copy(source: Path, target: Path) -> None:
    """Copy a model program's text file into a tracked folder with LF line ends.

    The programs write CRLF on Windows. The kept copies are stored with LF, so
    that a rerun shows only real changes.
    """
    write_whole(target, source.read_bytes().replace(b"\r\n", b"\n"))


def read_csv(path: Path) -> list[dict]:
    """Rows of a CSV file as dictionaries, with surrounding spaces trimmed."""
    with path.open(newline="", encoding="utf-8") as handle:
        return [{k: (v or "").strip() for k, v in row.items()} for row in csv.DictReader(handle)]


def write_csv(path: Path, rows: list[dict], columns: list[str] | None = None) -> None:
    """Write dictionaries to a CSV file with LF line ends and a fixed column order."""
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = columns or list(rows[0].keys())
    text = io.StringIO(newline="")
    writer = csv.DictWriter(text, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    write_whole(path, text.getvalue().encode("utf-8"))
