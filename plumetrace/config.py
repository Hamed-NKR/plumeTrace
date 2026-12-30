"""Paths and the configuration files.

The case is read from ``config/site.toml``: the site, its sources, the
scenarios, the objectives and the stations. Everything else a step needs that
is a choice rather than physics sits in one file per topic beside it, for
example ``config/aermod.toml`` or ``config/calpuff.toml``, and is read with
``load("aermod")``. Physical constants and unit conversions stay in
``units.py``.

A further case lives in ``cases/<name>/``. Its site is in ``case.toml``, and
its inventory, results, figures and model files are beside it. ``select()``
turns every path of this module that belongs to a case to that folder, so
other modules read the paths when they need them and keep no copy. The model
programs and the downloads are shared by all cases.

Folders whose names start with an underscore hold downloads, executables and
bulky model output. They are not tracked and are rebuilt by the fetch and run
steps.
"""

from __future__ import annotations

import contextlib
import csv
import io
import os
import re
import time
import tomllib
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
CASES = ROOT / "cases"
TOOLS = ROOT / "_tools"
RAW = ROOT / "_raw"

# The folders of the selected case, which is the one at the root until select() names another.
CASE = ROOT
INVENTORY = ROOT / "inventory"
RESULTS = ROOT / "results"
FIGURES = ROOT / "figures"
MET = ROOT / "met"
MODELS = ROOT / "models"
WORK = ROOT / "_work"

CASE_FILE = "case.toml"


class DataError(ValueError):
    """Input data that cannot be used, such as a station file with a stamp that occurs twice."""


def select(name: str = "") -> None:
    """Take ``cases/<name>`` as the case of every later step, or the case at the root when no name is given."""
    global CASE, INVENTORY, RESULTS, FIGURES, MET, MODELS, WORK
    folder = CASES / name if name else ROOT
    if name and not re.fullmatch("[a-z][a-z0-9_-]*", name):
        raise DataError(
            f"{name} cannot be the name of a case, which starts with a small letter and has only small letters, digits, hyphens and underscores"
        )
    if name and not (folder / CASE_FILE).is_file():
        raise DataError(f"there is no case {name}, because cases/ has no folder of that name with a {CASE_FILE}")
    CASE = folder
    INVENTORY, RESULTS, FIGURES = folder / "inventory", folder / "results", folder / "figures"
    MET, MODELS, WORK = folder / "met", folder / "models", folder / "_work"


def further() -> bool:
    """Whether the selected case is one of those in ``cases/``, and not the one at the root."""
    return CASE.parent == CASES


def source(name: str) -> Path:
    """The file that gives one part of the configuration of the selected case.

    The case at the root has every part in ``config/``. Any other case has its
    site in ``case.toml``, which lists under ``own_settings`` the topics that
    the case keeps in a ``config/`` folder of its own. The remaining topics are
    shared with the case at the root.
    """
    if not further():
        return CONFIG_DIR / f"{name}.toml"
    if name == "site":
        return CASE / CASE_FILE
    own = name in _read(CASE / CASE_FILE)["own_settings"]
    return (CASE / "config" if own else CONFIG_DIR) / f"{name}.toml"


@lru_cache(maxsize=None)
def _read(path: Path) -> dict:
    with path.open("rb") as handle:
        return tomllib.load(handle)


def load(name: str) -> dict:
    """One part of the configuration of the selected case, such as ``aermod``, as a dictionary.

    A file is read once per run and cached, so every module sees the same
    values. A missing file is an error rather than an empty default, so that a
    setting can never fall back silently to a value written in the code.
    """
    return _read(source(name))


def site() -> dict:
    """The case definition as a dictionary, from ``config/site.toml`` or the ``case.toml`` of a further case."""
    return load("site")


def scenarios() -> dict[str, dict]:
    """The scenarios of the case by id, in the order of the result tables."""
    return {scenario["id"]: scenario for scenario in site()["scenarios"]["run"]}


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
