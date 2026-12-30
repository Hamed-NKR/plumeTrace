"""Reference values for the outputs, and the comparison against them.

``record()`` saves the present outputs into ``reference/`` and ``compare()``
lists every difference between the outputs and that record. The folders, the
tolerances, the row keys and the normalization of run dates and times are read
from ``reference/settings.toml``. Tables are kept as copies and compared cell by
cell. Every other file is compared by the hash of its normalized content.

Once a reference exists it is replaced only on purpose. ``record()`` needs a
reason and a confirmation code that belongs to the differences found and to
the content being accepted. Only files with a difference are replaced, so a
table that passed keeps its recorded values. The reason, the differences and
the replaced copies are kept in ``reference/history/``.
"""

from __future__ import annotations

import csv
import hashlib
import io
import math
import re
import shutil
import tomllib
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, fields
from datetime import date
from decimal import MAX_EMAX, MAX_PREC, MIN_EMIN, Decimal, localcontext
from fnmatch import fnmatchcase
from pathlib import Path

from . import config
from .config import read_csv, write_csv

SETTINGS = "settings.toml"
MANIFEST = "manifest.csv"
TABLES = "tables"
HISTORY = "history"
LOCK = "recording.lock"
ACCEPTED = "accepted_manifest.csv"
# A cell is a number only when the whole of it is one, without spaces or digit separators.
NUMBER = re.compile(r"[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)?")


class ReferenceSetError(Exception):
    """The reference cannot be read, or a recording was refused."""


@dataclass(frozen=True)
class Difference:
    """One difference between the outputs and the reference."""

    kind: str
    path: str
    key: str = ""
    column: str = ""
    expected: str = ""
    found: str = ""
    tolerance: str = ""

    def __str__(self) -> str:
        parts = [f"{self.kind}: {self.path}"]
        if self.key:
            parts.append(f"row {self.key}")
        if self.column:
            parts.append(f"column {self.column}")
        if self.expected or self.found:
            parts.append(f"expected '{self.expected}', found '{self.found}'")
        if self.tolerance:
            parts.append(f"tolerance {self.tolerance}")
        return ", ".join(parts)


def compare(root: Path | None = None, reference: Path | None = None) -> list[Difference]:
    """Every difference between the outputs under ``root`` and the reference. An empty list is a match."""
    root, reference = _locations(root, reference)
    settings, text = _settings(reference)
    return _differences(_files(root, settings) | {SETTINGS: text}, _manifest(reference), reference, settings)


def print_differences() -> None:
    """The ``compare`` step: every difference between the outputs and the reference. Any difference is a failure."""
    try:
        differences = compare()
    except ReferenceSetError as error:
        raise SystemExit(f"compare: {error}") from None
    for difference in differences:
        print(difference)
    if differences:
        raise SystemExit(f"compare: {_count(differences)} from the reference values")
    print("compare: the outputs match the reference values")


def accept(reason: str = "", confirm: str = "") -> None:
    """The ``record`` step: save the present outputs as the reference, with a reason and the code of the differences."""
    try:
        differences = record(reason=reason, confirm=confirm)
    except ReferenceSetError as error:
        raise SystemExit(f"record: {error}") from None
    print(f"record: the reference values are saved, with {_count(differences)} accepted")


def record(
    root: Path | None = None, reference: Path | None = None, reason: str = "", confirm: str = ""
) -> list[Difference]:
    """Save the outputs under ``root`` as the reference and return the differences that were accepted.

    The first recording needs no arguments. Replacing a reference needs a
    ``reason`` and ``confirm``. A call without the right ``confirm`` changes
    nothing and names the code for the present differences. A damaged reference
    copy has to be restored before anything is replaced.
    """
    root, reference = _locations(root, reference)
    with _one_recording(reference):
        return _record(root, reference, reason, confirm)


@contextmanager
def _one_recording(reference: Path) -> Iterator[None]:
    """Hold the reference for one recording, so that two cannot replace it from the same starting point."""
    lock = reference / LOCK
    try:
        lock.open("x").close()
    except FileExistsError:
        raise ReferenceSetError(f"another recording holds {lock}. Delete it if none is running") from None
    except FileNotFoundError:
        raise ReferenceSetError(f"{reference / SETTINGS} is missing") from None
    try:
        yield
    finally:
        lock.unlink(missing_ok=True)


def _record(root: Path, reference: Path, reason: str, confirm: str) -> list[Difference]:
    settings, text = _settings(reference)
    present = _files(root, settings) | {SETTINGS: text}  # read once, so what is confirmed is what gets written
    if len(present) == 1:  # the settings alone
        raise ReferenceSetError(f"no files found under {', '.join(settings['folders'])}")
    entries = _entries(present, settings)

    if not (reference / MANIFEST).exists():
        if (reference / TABLES).exists() or (reference / HISTORY).exists():
            raise ReferenceSetError(
                f"{MANIFEST} is missing while {TABLES} or {HISTORY} exists. Restore the reference from git. "
                f"After an interrupted first recording, delete {TABLES} instead"
            )
        _write(reference, present, entries, set(present), {})
        return []

    recorded = _manifest(reference)  # read once, so what is confirmed is what gets replaced
    differences = _differences(present, recorded, reference, settings)
    if not differences:
        raise ReferenceSetError("the outputs match the reference, so there is nothing to record")
    listed = "\n".join(str(difference) for difference in differences)
    if any(difference.kind == "reference copy altered" for difference in differences):
        raise ReferenceSetError(
            f"{listed}\nNothing was recorded. Restore the altered reference copies first, from git or from "
            f"the previous folder of the last entry in {HISTORY}. A copy without an expected hash is not in the "
            f"manifest and has no earlier version, so move it out of {TABLES} after checking it"
        )
    if not reason.strip():
        raise ReferenceSetError("replacing the reference needs a reason")
    changed = {difference.path for difference in differences}
    code = _confirmation(
        differences,
        [recorded[path] for path in sorted(changed & recorded.keys())],
        [entry for entry in entries if entry["path"] in changed],
    )
    if confirm != code:
        raise ReferenceSetError(
            f"{listed}\n{_count(differences)}. Nothing was recorded. "
            f"To accept them, record again with the confirmation code {code}"
        )
    entries = [entry if entry["path"] in changed else recorded[entry["path"]] for entry in entries]
    tables = {path: row["sha256"] for path, row in recorded.items() if row["kind"] == "table"}
    if _manifest(reference) != recorded:
        raise ReferenceSetError(f"{MANIFEST} was changed during the recording, so nothing was recorded")
    _keep_history(reference, reason.strip(), differences, entries)
    _write(reference, present, entries, changed, tables)
    return differences


def _differences(
    present: dict[str, bytes], recorded: dict[str, dict], reference: Path, settings: dict
) -> list[Difference]:
    differences = []
    for path in sorted(recorded.keys() | present.keys()):
        copy = _saved_copy(path, reference)  # read once, so the values compared are those that were checked
        altered = _altered_copy(path, copy, recorded.get(path))
        if altered:
            differences.append(altered)
        elif path not in present:
            differences.append(Difference("missing file", path, expected=recorded[path]["sha256"]))
        elif path not in recorded:
            differences.append(Difference("new file", path, found=_digest(path, present[path], settings)))
        elif recorded[path]["kind"] != _kind(path, settings):
            was, now = (
                f"{entry['kind']} {entry['sha256']}" for entry in (recorded[path], _entry(path, present, settings))
            )
            differences.append(Difference("kind of comparison changed", path, expected=was, found=now))
        elif recorded[path]["kind"] == "table":
            differences += _compare_table(path, present[path], copy or b"", settings)
        else:
            found = _digest(path, present[path], settings)
            if found != recorded[path]["sha256"]:
                differences.append(
                    Difference(
                        "content changed", path, expected=recorded[path]["sha256"], found=found, tolerance="exact"
                    )
                )
    return differences + _unlisted_copies(reference, recorded)


def _unlisted_copies(reference: Path, recorded: dict[str, dict]) -> list[Difference]:
    """Saved tables that the manifest does not list. They come from an edit of the reference or from an interrupted recording."""
    folder = reference / TABLES
    listed = {path for path, entry in recorded.items() if entry["kind"] == "table"}
    saved = {path.relative_to(folder).as_posix(): path for path in folder.rglob("*") if path.is_file()}
    return [
        Difference("reference copy altered", name, found=hashlib.sha256(saved[name].read_bytes()).hexdigest())
        for name in sorted(saved.keys() - listed)
    ]


def _count(differences: list[Difference]) -> str:
    return "1 difference" if len(differences) == 1 else f"{len(differences)} differences"


def _locations(root: Path | None, reference: Path | None) -> tuple[Path, Path]:
    root = Path(root) if root else config.CASE
    return root, Path(reference) if reference else root / "reference"


def _settings(reference: Path) -> tuple[dict, bytes]:
    """The settings and the bytes they were read from.

    The bytes are compared like any other file, so that a wider tolerance is a
    difference that needs a reason too.
    """
    path = reference / SETTINGS
    if not path.exists():
        raise ReferenceSetError(f"{path} is missing")
    text = path.read_bytes()
    settings = tomllib.loads(text.decode("utf-8"), parse_float=Decimal)
    for name in ("absolute", "relative"):
        value = Decimal(str(settings["tolerance"][name]))
        if not value.is_finite() or value < 0:
            raise ReferenceSetError(f"the {name} tolerance has to be zero or positive")
        settings["tolerance"][name] = value
    return settings, text


def _manifest(reference: Path) -> dict[str, dict]:
    path = reference / MANIFEST
    if not path.exists():
        raise ReferenceSetError("no reference has been recorded")
    rows = read_csv(path)
    repeated = [name for name, count in Counter(row["path"] for row in rows).items() if count > 1]
    if repeated:
        raise ReferenceSetError(f"{MANIFEST} lists {', '.join(repeated)} more than once. Restore it from git")
    return {row["path"]: row for row in rows}


def _files(root: Path, settings: dict) -> dict[str, bytes]:
    """The content of the compared files, keyed by their path from ``root`` with forward slashes."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for folder in settings["folders"]
        for path in (root / folder).rglob("*")
        if path.is_file()
    }


def _is_table(path: str, settings: dict) -> bool:
    return any(fnmatchcase(path, pattern) for pattern in settings["tables"])


def _kind(path: str, settings: dict) -> str:
    """How a file is compared, as it stands in the manifest."""
    return "table" if _is_table(path, settings) else "hash"


def _entry(path: str, present: dict[str, bytes], settings: dict) -> dict[str, str]:
    """The manifest row of one present file."""
    return {"path": path, "kind": _kind(path, settings), "sha256": _digest(path, present[path], settings)}


def _digest(path: str, content: bytes, settings: dict) -> str:
    """SHA-256 of a file. Tables are hashed as they are.

    Where normalization rules name the file, the hash covers the normalized
    content and the lines on which each rule replaced a stamp, so a marker
    already in the output does not pass for a replaced stamp.
    """
    rules = [rule for rule in settings.get("normalize", []) if fnmatchcase(path, rule["files"])]
    if rules and not _is_table(path, settings):
        text = content.decode("latin-1")  # every byte survives the round trip
        stamped = []
        for rule in rules:
            text, lines = _replace_stamps(rule, text)
            stamped.append(lines)
        content = f"{stamped}\n{text}".encode("latin-1")
    return hashlib.sha256(content).hexdigest()


def _replace_stamps(rule: dict, text: str) -> tuple[str, list[int]]:
    """The text with one rule applied, and the line of each match."""
    lines = []

    def marker(match: re.Match[str]) -> str:
        lines.append(match.string.count("\n", 0, match.start()))
        return match.expand(rule["replacement"])

    return re.sub(rule["pattern"], marker, text), lines


def _entries(present: dict[str, bytes], settings: dict) -> list[dict]:
    """Manifest rows for the present files. Every table has to be readable and uniquely keyed."""
    entries = []
    for path in sorted(present):
        if _is_table(path, settings):
            if path not in settings["keys"]:
                raise ReferenceSetError(f"no row key is set for {path} in {SETTINGS}")
            header, rows = _read_table(path, present[path])
            keys = settings["keys"][path]
            if header and not set(keys) <= set(header):
                raise ReferenceSetError(f"{path} lacks a key column of {keys}")
            if header and len(_by_key(header, rows, keys)) != len(rows):
                raise ReferenceSetError(f"{path} has rows with the same key {keys}")
        entries.append(_entry(path, present, settings))
    return entries


def _read_table(path: str, content: bytes) -> tuple[list[str], list[list[str]]]:
    try:
        rows = list(csv.reader(io.StringIO(content.decode("utf-8"), newline=""), strict=True))
    except (UnicodeDecodeError, csv.Error) as error:
        raise ReferenceSetError(f"{path} cannot be read as a table ({error})") from error
    if not rows:
        return [], []
    header, body = rows[0], rows[1:]
    if len(set(header)) != len(header):
        raise ReferenceSetError(f"{path} repeats a column name")
    if any(len(row) != len(header) for row in body):
        raise ReferenceSetError(f"{path} has a row whose length differs from the header")
    return header, body


def _by_key(header: list[str], rows: list[list[str]], keys: list[str]) -> dict[tuple, dict]:
    named = (dict(zip(header, row)) for row in rows)
    return {tuple(row[key] for key in keys): row for row in named}


def _label(keys: list[str], values: tuple) -> str:
    return "; ".join(f"{key}={value}" for key, value in zip(keys, values))


def _saved_copy(path: str, reference: Path) -> bytes | None:
    """The saved copy of a table, or None when there is none."""
    saved = reference / TABLES / path
    return saved.read_bytes() if saved.is_file() else None


def _altered_copy(path: str, copy: bytes | None, entry: dict | None) -> Difference | None:
    """The difference for a recorded table whose saved copy is missing or no longer matches the manifest."""
    if not entry or entry["kind"] != "table":
        return None
    found = "no copy" if copy is None else hashlib.sha256(copy).hexdigest()
    if found == entry["sha256"]:
        return None
    return Difference("reference copy altered", path, expected=entry["sha256"], found=found)


def _compare_table(path: str, content: bytes, copy: bytes, settings: dict) -> list[Difference]:
    keys = settings["keys"].get(path)
    if not keys:
        raise ReferenceSetError(f"no row key is set for {path} in {SETTINGS}")
    try:
        old_header, old_rows = _read_table(path, copy)
        header, rows = _read_table(path, content)
    except ReferenceSetError as error:
        return [Difference("unreadable table", path, found=str(error))]

    differences = [Difference("missing column", path, column=name) for name in old_header if name not in header]
    differences += [Difference("new column", path, column=name) for name in header if name not in old_header]
    shared_old = [name for name in old_header if name in header]
    shared_new = [name for name in header if name in old_header]
    if shared_old != shared_new:
        differences.append(
            Difference("column order changed", path, expected=", ".join(old_header), found=", ".join(header))
        )

    if not set(keys) <= set(header) or not set(keys) <= set(old_header):
        # Without the key columns the rows cannot be matched. Their numbers are still reported.
        if rows or old_rows:
            differences.append(
                Difference("rows not compared", path, expected=f"{len(old_rows)} rows", found=f"{len(rows)} rows")
            )
        return differences

    old, new = _by_key(old_header, old_rows, keys), _by_key(header, rows, keys)
    old_positions, positions = _positions(old_header, old_rows, keys), _positions(header, rows, keys)
    # A repeated key cannot say which row is which. It is reported and the other rows are still compared.
    for side, side_header, side_rows in (("expected", old_header, old_rows), ("found", header, rows)):
        counts = Counter(tuple(dict(zip(side_header, row))[key] for key in keys) for row in side_rows)
        for key, count in counts.items():
            if count > 1:
                differences.append(
                    Difference("repeated row key", path, key=_label(keys, key), **{side: f"{count} rows"})
                )
                old.pop(key, None)
                new.pop(key, None)
    pairs, row_differences = _pair_rows(path, keys, old, new, old_positions, positions)
    differences += row_differences

    columns = [name for name in old_header if name in header and name not in keys]
    for old_key, new_key in pairs:
        for name in columns:
            difference = _compare_cell(
                path, _label(keys, old_key), name, old[old_key][name], new[new_key][name], settings["tolerance"]
            )
            if difference:
                differences.append(difference)
    return differences


def _positions(header: list[str], rows: list[list[str]], keys: list[str]) -> dict[tuple, int]:
    """Where each key first stands in the table, counted from zero over all rows."""
    positions: dict[tuple, int] = {}
    for position, row in enumerate(rows):
        positions.setdefault(tuple(dict(zip(header, row))[key] for key in keys), position)
    return positions


def _pair_rows(
    path: str, keys: list[str], old: dict, new: dict, old_positions: dict, positions: dict
) -> tuple[list[tuple], list[Difference]]:
    """The rows to compare cell by cell, and the differences in which rows there are.

    A recorded row and a new row in the same position, neither found under its
    own key on the other side, are one row whose key changed.
    """
    old_order, new_order = list(old), list(new)
    standing = {positions[key]: key for key in new_order}
    pairs = [(key, key) for key in old_order if key in new]
    differences = []
    renamed = set()
    for key in old_order:
        if key in new:
            continue
        other = standing.get(old_positions[key])
        if other is not None and other not in old:
            renamed.add(other)
            pairs.append((key, other))
            differences.append(
                Difference(
                    "row key changed",
                    path,
                    key=_label(keys, key),
                    expected=_label(keys, key),
                    found=_label(keys, other),
                )
            )
        else:
            whole = f"row {old_positions[key] + 1}: {_label(old[key], tuple(old[key].values()))}"
            differences.append(Difference("missing row", path, key=_label(keys, key), expected=whole))
    for key in new_order:
        if key not in old and key not in renamed:
            whole = f"row {positions[key] + 1}: {_label(new[key], tuple(new[key].values()))}"
            differences.append(Difference("new row", path, key=_label(keys, key), found=whole))
    shared_old = [key for key in old_order if key in new]
    shared_new = [key for key in new_order if key in old]
    differences += [
        Difference("row order changed", path, expected=_label(keys, before), found=_label(keys, after))
        for before, after in zip(shared_old, shared_new)
        if before != after
    ]
    return pairs, differences


def _number(text: str) -> Decimal | None:
    """The exact value of a numeric cell, or None where the cell is not a usable number.

    A number beyond the range of a float is refused, because an exact difference
    with it could need more digits than the memory holds.
    """
    if not NUMBER.fullmatch(text):
        return None
    if not re.split("[eE]", text)[0].strip("+-0."):
        return Decimal(0)  # a zero written with a huge exponent would lengthen the difference
    rounded = float(text)
    return Decimal(text) if math.isfinite(rounded) and rounded != 0 else None


def _compare_cell(path: str, key: str, column: str, expected: str, found: str, tolerance: dict) -> Difference | None:
    wanted, value = _number(expected), _number(found)
    if wanted is None:
        if found == expected:
            return None
        return Difference("text changed", path, key, column, expected, found, "exact")
    applied = f"absolute {tolerance['absolute']}, relative {tolerance['relative']}"
    if value is None:
        return Difference("non-numeric value", path, key, column, expected, found, applied)
    with localcontext(prec=MAX_PREC, Emax=MAX_EMAX, Emin=MIN_EMIN):  # exact
        limit = max(tolerance["absolute"], tolerance["relative"] * abs(wanted))
        if abs(value - wanted) <= limit:
            return None
    return Difference("value outside tolerance", path, key, column, expected, found, applied)


def _confirmation(differences: list[Difference], replaced: list[dict], accepted: list[dict]) -> str:
    """A code for these differences, the recorded files they replace and the content that replaces them."""
    listed = repr(([asdict(difference) for difference in differences], replaced, accepted))
    return hashlib.sha256(listed.encode("utf-8")).hexdigest()[:12]


def _keep_history(reference: Path, reason: str, differences: list[Difference], entries: list[dict]) -> None:
    """Keep the reason, every old and new value, and the replaced manifest and tables."""
    taken = [int(path.name) for path in (reference / HISTORY).glob("*") if path.name.isdigit()]
    entry = reference / HISTORY / f"{max(taken, default=0) + 1:03d}"
    (entry / "previous").mkdir(parents=True)
    (entry / "reason.txt").write_bytes(f"{date.today().isoformat()}\n{reason}\n".encode())
    write_csv(entry / "differences.csv", [asdict(d) for d in differences], [f.name for f in fields(Difference)])
    shutil.copyfile(reference / MANIFEST, entry / "previous" / MANIFEST)
    write_csv(entry / ACCEPTED, entries, ["path", "kind", "sha256"])
    for path in sorted({difference.path for difference in differences}):
        saved = reference / TABLES / path
        if saved.is_file():
            target = entry / "previous" / TABLES / path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(saved, target)


def _write(
    reference: Path, present: dict[str, bytes], entries: list[dict], changed: set[str], recorded: dict[str, str]
) -> None:
    """Write the changed table copies, delete the retired ones, then swap in the new manifest.

    ``recorded`` holds the hashes of the table copies being replaced. Only those
    copies may be deleted or overwritten, and only while they still match.
    """
    tables = {entry["path"] for entry in entries if entry["kind"] == "table"}
    for path in sorted((changed & recorded.keys()) - tables):
        _expect_copy(reference, path, recorded[path])
        (reference / TABLES / path).unlink()
    for path in sorted(tables & changed):
        target = reference / TABLES / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if path in recorded:
            _expect_copy(reference, path, recorded[path])
        with target.open("wb" if path in recorded else "xb") as handle:
            handle.write(present[path])
    pending = reference / f"{MANIFEST}.new"
    write_csv(pending, entries, ["path", "kind", "sha256"])
    pending.replace(reference / MANIFEST)


def _expect_copy(reference: Path, path: str, sha256: str) -> None:
    """Stop before a saved copy is lost that changed after it was checked and kept in the history."""
    if _altered_copy(path, _saved_copy(path, reference), {"kind": "table", "sha256": sha256}):
        raise ReferenceSetError(f"the saved copy of {path} changed during the recording, so it was left as it is")
