"""Safe model runs: one folder per run, a run key and a completion record.

A model program that is stopped halfway leaves files that look like results.
Each run therefore works in a staging folder beside its own. The folder moves
into place in one step, after the program has reported success, its output has
been checked and the completion record ``run.json`` has been written.

The record holds the run key, which is made of the input files, the program
files, the code that writes and reads them, and the settings that are in no
input file. A finished run is used again only when its record holds the same
key, its output passes the same checks and no file has changed since.
Otherwise it is discarded and run again. The old folder is deleted only when
its record describes every file in it, byte for byte. Any other folder is moved
to ``_work/unrecorded``, because its files may exist nowhere else.

A run is registered in ``_work/processes`` before its program starts, and the
entry goes when the program has ended. An entry that stays behind names the
program, its folder and, once it has started, its process number, so a program
that outlives its session can be found. The next run of the same folder stops while it is alive.

The time limits and the success messages are in ``config/runs.toml``.
"""

from __future__ import annotations

import ast
import contextlib
import datetime as dt
import hashlib
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import time
import traceback
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import config

LOG = logging.getLogger(__name__)
RECORD = "run.json"
CRASHED = 0xC0000000  # Windows reports a program that it had to end with an exit code from here on

Facts = dict[str, Any]


class RunError(RuntimeError):
    """A model run that did not finish, or output that cannot be used."""


# ------------------------------------------------------------------------ run key


def sha256(path: Path) -> str:
    """SHA-256 of a file as a hexadecimal string."""
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def code_version(*sources: str | Path) -> str:
    """One SHA-256 over this module and the given source files.

    The parsed code is read, so a comment, a docstring or a line break does not
    count as a change. A module calls this when it is imported, so an edit made
    while a step is running does not count for that step.
    """
    digest = hashlib.sha256()
    for source in (Path(__file__), *(Path(s) for s in sources)):
        digest.update(ast.dump(ast.parse(source.read_text(encoding="utf-8"), optimize=2)).encode())
    return digest.hexdigest()


def _difference(old: Mapping[str, Any], new: Mapping[str, Any]) -> str | None:
    """The first part of the run key that differs, in words, or None."""
    for part in new:
        was, now = old.get(part), new[part]
        if was == now:
            continue
        if isinstance(was, dict) and isinstance(now, dict):
            names = sorted(k for k in was.keys() | now.keys() if was.get(k) != now.get(k))
            return f"{part} changed ({', '.join(names)})"
        return f"{part} changed"
    return None


# ------------------------------------------------------------------------- record


def _read_json(path: Path) -> dict[str, Any] | None:
    """A JSON object, or None when the file is missing or holds something else. Any other failure to read it is an error."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError, ValueError:
        return None
    except OSError:
        if path.is_dir():
            return None
        raise
    return data if isinstance(data, dict) else None


def _write_json(path: Path, data: Mapping[str, Any]) -> None:
    """Write a JSON file under another name and move it into place."""
    partial = path.with_name(path.name + ".partial")
    partial.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8", newline="\n")
    _patiently(lambda: partial.replace(path))


def _listed(record: Mapping[str, Any] | None) -> dict[str, Any]:
    """The files that a record lists, by name. Empty when there is no usable record."""
    files = record.get("files") if record else None
    return files if isinstance(files, dict) else {}


def _describe(path: Path) -> dict[str, Any]:
    """Size and hash of a file, as they stand in a record."""
    return {"bytes": path.stat().st_size, "sha256": sha256(path)}


def _damage(folder: Path, record: Mapping[str, Any] | None) -> str | None:
    """How a folder differs from its record, or None when it holds the files of the run and nothing else, byte for byte."""
    files = _listed(record)
    if not files:
        return f"{RECORD} cannot be read or lists no files"
    present = {p.name for p in folder.iterdir()}
    for name, was in files.items():
        if name not in present or (folder / name).is_dir():
            return f"{name} is missing"
        if _describe(folder / name) != was:
            return f"{name} has changed since the run"
    added = present - files.keys() - {RECORD}
    return f"{', '.join(sorted(added))} did not come from the run" if added else None


def _checked[T](verify: Callable[[Path], T], folder: Path) -> T:
    """What ``verify`` returns for a folder. What damaged output causes there becomes a ``RunError``."""
    try:
        return verify(folder)
    except RunError, PermissionError, MemoryError:
        raise  # a file that another program holds, or a full memory, says nothing about the output
    except Exception as error:
        raise RunError(f"the output in {folder} cannot be read ({type(error).__name__}: {error})") from error


def require(folder: Path, verify: Callable[[Path], object]) -> None:
    """Stop when a file in a folder is not as its run left it, or its output does not pass ``verify``. Meant for the readers of a run.

    A folder without a record is read with a warning, because its run may have
    been disturbed in a way the output does not show.
    """
    try:
        present = os.listdir(folder)
    except FileNotFoundError:
        raise RunError(f"there is no run in {folder}") from None
    if RECORD in present:
        damage = _damage(folder, _read_json(folder / RECORD))
        if damage:
            raise RunError(f"the run in {folder} cannot be used: {damage}")
    else:
        LOG.warning("runs: %s has no completion record, so its run is not known to have finished", folder)
    _checked(verify, folder)


# ------------------------------------------------------------------------ folders


def _patiently(action: Callable[[], object]) -> None:
    """Do a file operation, trying again for a while when it fails, as it does while another program uses the file."""
    placement = config.load("runs")["placement"]
    for left in reversed(range(placement["attempts"])):
        try:
            action()
            return
        except OSError:
            if not left:
                raise
            time.sleep(placement["wait_s"])


def _remove(folder: Path) -> None:
    """Delete a folder that this module made, if it is there."""
    if folder.exists():
        _patiently(lambda: shutil.rmtree(folder))


def unused(path: Path) -> Path:
    """The path itself, or with the first number from 2 on that gives a name not taken yet."""
    name, n = path.name, 1
    while path.exists():
        n += 1
        path = path.with_name(f"{name}_{n}")
    return path


def _let_go(error: BaseException) -> None:
    """Release the files that the steps behind an error still hold open, because Windows does not move a folder with an open file."""
    step: BaseException | None = error
    while step is not None:
        traceback.clear_frames(step.__traceback__)
        step = step.__cause__ or step.__context__


def discard(folder: Path) -> None:
    """Clear the place of a run. A folder is deleted when it is as its record describes it, and moved aside otherwise."""
    if not folder.exists():
        return
    if not any(folder.iterdir()) or _damage(folder, _read_json(folder / RECORD)) is None:
        # Renamed first, so that a deletion cut short leaves nothing in the place of a run.
        old = folder.with_name(folder.name + ".discarded")
        _remove(old)
        _patiently(lambda: folder.rename(old))
        _remove(old)
        return
    aside = config.WORK / "unrecorded" / folder.parent.name
    aside.mkdir(parents=True, exist_ok=True)
    target = unused(aside / folder.name)
    _patiently(lambda: folder.rename(target))
    LOG.warning("runs: %s is not as a completion record describes it and was moved to %s", folder, target)


# ---------------------------------------------------------------------- processes


def _start_time(pid: int) -> int | None:
    """When a running process was started, in the system's own count, or None when it is not running.

    The start time tells a process from a later one with the same number. It
    is 0 when the system does not give it, which matches any process.
    """
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        query, still_active, access_denied = 0x1000, 259, 5  # Windows API constants
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        handle = wintypes.HANDLE(kernel.OpenProcess(query, False, pid))
        if not handle:
            return 0 if ctypes.get_last_error() == access_denied else None
        try:
            code = wintypes.DWORD()
            created, *others = (wintypes.FILETIME() for _ in range(4))
            kernel.GetExitCodeProcess(handle, ctypes.byref(code))
            kernel.GetProcessTimes(handle, ctypes.byref(created), *(ctypes.byref(t) for t in others))
        finally:
            kernel.CloseHandle(handle)
        return (created.dwHighDateTime << 32 | created.dwLowDateTime) if code.value == still_active else None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    except PermissionError:
        return 0
    try:
        # After the name in brackets, /proc/<pid>/stat holds the state first and the start time as value 20.
        values = Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace").rpartition(")")[2].split()
    except OSError:
        return 0
    return None if values[0] == "Z" else int(values[19])


def _alive(process: Mapping[str, Any] | None) -> bool:
    """True when a registered process still runs."""
    if not process:
        return False
    now = _start_time(process["pid"])
    return now is not None and (now == process["started"] or 0 in (now, process["started"]))


def _identity(pid: int) -> dict[str, Any]:
    """The number and start time under which a process is registered. One that has ended already has no start time."""
    return {"pid": pid, "started": _start_time(pid)}


def _stop(process: subprocess.Popen[bytes]) -> None:
    """End a program and the programs it has started."""
    if process.poll() is None:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True, check=False)
        else:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
        process.kill()
    process.wait()


@contextlib.contextmanager
def _locked(register: Path) -> Iterator[None]:
    """Hold the register, so that one session at a time claims a run. The system frees the lock if the session ends."""
    with (register / "lock").open("ab") as handle:
        if sys.platform == "win32":
            import msvcrt

            handle.seek(0)
            _patiently(lambda: msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1))
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def _claim(target: Path) -> Path:
    """Register a run of a folder and return its entry. Stops when another run of the folder is under way."""
    register = config.WORK / "processes"
    register.mkdir(parents=True, exist_ok=True)
    entry = register / f"{target.parent.name}-{target.name}.json"
    with _locked(register):
        if entry.exists():
            _check_left(entry, target)
            LOG.warning("runs: an earlier run of %s was interrupted, and its unfinished files are discarded", target)
        _write_json(entry, {"folder": str(target), "state": "preparing", "session": _identity(os.getpid())})
    return entry


def _check_left(entry: Path, target: Path) -> None:
    """Stop unless the run behind an entry in the register is over."""
    left = _read_json(entry)
    if left is None:
        raise RunError(f"{entry} cannot be read. Delete it if no other run of {target} is under way")
    if _alive(left.get("program")):
        raise RunError(
            f"{left['command'][0]} still runs in {left['folder']} as process {left['program']['pid']}, "
            "started by an earlier session. Wait for it or stop it, then run this step again"
        )
    if _alive(left.get("session")):
        raise RunError(f"another run of {target} is under way in process {left['session']['pid']}")
    if left.get("state") == "starting":  # the session ended before it could note the process number
        raise RunError(
            f"an earlier session ended while it started {left['command'][0]} in {left['folder']}. "
            f"Check that the program does not run, delete {entry} and run this step again"
        )


# ---------------------------------------------------------------------------- run


@dataclass
class Run:
    """One model run in progress. ``folder`` is where its files are written until it is done."""

    target: Path
    folder: Path
    entry: Path
    programs: Sequence[Path]
    code: str
    settings: Mapping[str, Any]
    verify: Callable[[Path], Facts]
    key: dict[str, Any] = field(default_factory=dict)
    reused: bool = False
    exit_code: int | None = None
    process: subprocess.Popen[bytes] | None = None
    starting: bool = False
    limit_s: float = 0.0
    began: float = 0.0

    @property
    def name(self) -> str:
        """The run as it is named in messages, for example ``aermod unit``."""
        return f"{self.target.parent.name} {self.target.name}"

    def _programs(self) -> dict[str, str]:
        return {p.name: sha256(p) for p in self.programs}

    def fix_key(self) -> None:
        """Take the run key from the files written so far, which are the inputs, and from the programs and the code."""
        self.key = {
            "inputs": {p.name: sha256(p) for p in sorted(self.folder.iterdir()) if p.is_file() and p.name != RECORD},
            "programs": self._programs(),
            "code": self.code,
            "settings": dict(self.settings),
        }

    def reuse(self, repeat: bool = False) -> bool:
        """True when a finished run with the same key is in place and intact. Otherwise its place is cleared.

        Called when the input files are written and before anything else is.
        ``repeat`` asks for a new run even when the one in place would do.
        """
        self.fix_key()
        if self.target.exists():
            reason = "it is to be repeated" if repeat else self._mismatch()
            if reason is None:
                LOG.info("%s: finished run kept", self.name)
                self.reused = True
                return True
            LOG.info("%s: run again, because %s", self.name, reason)
            discard(self.target)
        return False

    def _mismatch(self) -> str | None:
        """Why the run in place cannot stand for this one, or None when it can."""
        record = _read_json(self.target / RECORD)
        if record is None:
            return "there is no readable completion record"
        key = record.get("key")
        difference = _difference(key if isinstance(key, dict) else {}, self.key)
        if difference:
            return difference
        damage = _damage(self.target, record)
        if damage:
            return damage
        try:
            facts = _checked(self.verify, self.target)
        except RunError as error:
            return str(error)
        return None if facts == record.get("facts") else f"its output now reads {facts}, not {record.get('facts')}"

    def launch(
        self,
        command: Sequence[str | Path],
        limit_s: float,
        console: str = "run.log",
        answers: str | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        """Start the program in the run folder, registered first, with its screen output in ``console``.

        ``answers`` names the file in the folder that is read in place of the keyboard.
        """
        if not self.key:
            self.fix_key()
        words = [str(word) for word in command]
        entry: dict[str, Any] = {
            "state": "starting",
            "session": _identity(os.getpid()),
            "folder": str(self.folder),
            "command": words,
            "limit_s": limit_s,
            "registered": _now(),
        }
        _write_json(self.entry, entry)
        self.limit_s, self.began = limit_s, time.monotonic()
        typed = (self.folder / answers).open("rb") if answers else contextlib.nullcontext()
        with (self.folder / console).open("wb") as out, typed as keyboard:
            self.starting = True  # stays when the session is interrupted before the process number is known
            try:
                self.process = subprocess.Popen(
                    words,
                    cwd=self.folder,
                    stdin=keyboard,
                    stdout=out,
                    stderr=subprocess.STDOUT,
                    env=env,
                    start_new_session=sys.platform != "win32",
                )
            except OSError:  # the program did not start
                self.starting = False
                raise
            self.starting = False
        _write_json(self.entry, entry | {"state": "running", "program": _identity(self.process.pid)})

    @property
    def crashed(self) -> bool:
        """True when the system had to end the program."""
        return self.exit_code is not None and (self.exit_code < 0 or self.exit_code >= CRASHED)

    def wait(self, may_crash: bool = False) -> int:
        """Wait for the program and return its exit code. A program over its time limit is stopped.

        A crash is an error, unless ``may_crash`` leaves it to the caller.
        """
        assert self.process is not None, "launch comes first"
        try:
            self.exit_code = self.process.wait(timeout=max(0.0, self.began + self.limit_s - time.monotonic()))
        except subprocess.TimeoutExpired:
            _stop(self.process)
            raise RunError(f"{self.name}: stopped at its time limit of {self.limit_s:g} s") from None
        if self.crashed and not may_crash:
            raise RunError(f"{self.name}: the program crashed with exit code {self.exit_code}")
        return self.exit_code

    def complete(self) -> None:
        """Check the output, write the completion record and move the folder into place."""
        assert self.exit_code is not None, "wait comes first"
        facts = _checked(self.verify, self.folder)
        if self._programs() != self.key["programs"]:
            raise RunError(f"{self.name}: a program file was replaced during the run")
        files = {p.name: _describe(p) for p in sorted(self.folder.iterdir()) if p.is_file()}
        changed = [name for name, digest in self.key["inputs"].items() if files.get(name, {}).get("sha256") != digest]
        if changed:
            raise RunError(f"{self.name}: the input {', '.join(changed)} was changed during the run")
        record = {
            "run": self.name,
            "finished": _now(),
            "exit_code": self.exit_code,
            "facts": facts,
            "key": self.key,
            "files": files,
        }
        _write_json(self.folder / RECORD, record)
        if self.target.exists():
            discard(self.target)
        _patiently(lambda: self.folder.rename(self.target))
        with contextlib.suppress(OSError):  # the run is done, and an older failed one can stay
            _remove(_failed(self.target))

    def abandon(self) -> None:
        """Stop the program if it still runs, and keep the files of the failed run beside its place."""
        if self.starting:
            return  # the program may run, so its folder and its entry stay as they are
        if self.process is not None:
            _stop(self.process)
        if self.folder.exists():
            kept = _failed(self.target)
            try:
                (self.folder / RECORD).unlink(missing_ok=True)
                _remove(kept)
                _patiently(lambda: self.folder.rename(kept))
            except OSError as error:  # the error that ended the run matters more than this one
                LOG.warning("%s: %s could not be moved (%s)", self.name, self.folder, error)
                kept = self.folder
            LOG.error("%s: the run did not finish. Its files are in %s", self.name, kept)


def _now() -> str:
    """The present time in UTC, to the second."""
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


def _failed(target: Path) -> Path:
    """Where the files of the last failed run of a folder are kept."""
    return target.with_name(target.name + ".failed")


@contextlib.contextmanager
def open_run(
    target: Path,
    *,
    programs: Sequence[Path],
    code: str,
    verify: Callable[[Path], Facts],
    settings: Mapping[str, Any] | None = None,
) -> Iterator[Run]:
    """One model run whose output ends up in ``target``.

    The caller writes the inputs to ``run.folder``, asks ``run.reuse()``, and
    if that is False launches the program and prepares the output in the same
    folder. When the block ends without an error, the output is checked with
    ``verify``, recorded and moved into place. ``verify`` returns the facts
    that go into the record, such as the hours, and raises an error when the
    output is not complete. ``code`` comes from ``code_version``, and
    ``settings`` holds what shapes the output and is in no input file.
    """
    entry = _claim(target)
    folder = target.with_name(target.name + ".staging")
    run = Run(target, folder, entry, programs, code, settings or {}, verify)
    try:
        _remove(folder)
        folder.mkdir(parents=True)
        yield run
        if run.reused:
            _remove(folder)
        else:
            run.complete()
    except BaseException as error:
        _let_go(error)
        run.abandon()
        raise
    finally:
        if not run.starting and (run.process is None or run.process.poll() is not None):
            _patiently(lambda: entry.unlink(missing_ok=True))


# ----------------------------------------------------------------- success message


def _marks(text: str, marks: Sequence[str]) -> list[str]:
    """The failure marks found in a text, whatever their case."""
    lower = text.lower()
    return [mark for mark in marks if mark.lower() in lower]


def failure_marks(folder: Path, console: str = "run.log") -> list[str]:
    """The marks of a failed run in the console output of a program."""
    text = (folder / console).read_text(encoding="ascii", errors="replace")
    return _marks(text, config.load("runs")["failure"]["marks"])


def check_success(folder: Path, model: str, name: str = "", console: str = "run.log") -> None:
    """Stop unless the listing of ``model`` holds its success message and nothing shows a failure after it.

    ``name`` is the stem of the input file, for the programs whose listing takes it.
    """
    settings = config.load("runs")
    listing = folder / settings["success"][model]["listing"].format(name=name)
    message = settings["success"][model]["message"]
    if not listing.is_file():
        raise RunError(f"{model} wrote no {listing.name} in {folder}")
    text = listing.read_text(encoding="ascii", errors="replace")
    _, found, after = text.partition(message)
    if not found:
        raise RunError(f'{model} did not report "{message}" in {listing}')
    bad = _marks(after, settings["failure"]["marks"]) or failure_marks(folder, console)
    if bad:
        raise RunError(f'{model} reported "{bad[0]}" although {listing} says it finished')
