"""Completion records and run keys, with stand-ins for the model programs. No model is run.

``FAKE_AERMOD`` reads the input file as AERMOD does and writes the same kinds
of files for a few receptors and two days. A file ``mode.txt`` beside the
program makes it fail in one of the ways a real run can. The stand-in for the
other programs copies output that was prepared beforehand.
"""

import json
import logging
import os
import shutil
import struct
import subprocess
import sys
import textwrap
import threading
import time
import zipfile
from pathlib import Path

import numpy as np
import pytest

from plumetrace import aermod, aerscreen, bpip, calpuff, checks, config, fetch, met, plots, post, runs, sensitivity

HOURS = 48
RECEPTORS = [{"index": i, "kind": "boundary", "x": 10.0 * i, "y": 5.0} for i in range(3)]
SOURCES = [
    {
        "id": name,
        "stack": name,
        "xy": [0.0, 0.0],
        "height": 12.0,
        "temperature": 700.0,
        "velocity": 30.0,
        "diameter": 0.5,
    }
    for name in ("A", "B")
]

FAKE_AERMOD = textwrap.dedent(r"""
    import json, os, struct, subprocess, sys, time
    from pathlib import Path

    program, source, listing = sys.argv[1:]
    mode = Path(program).with_name("mode.txt").read_text()
    count = Path(program).with_name("starts.txt")
    count.write_text(count.read_text() + "x")
    if mode == "dead":
        sys.exit(1)
    if mode == "upgrade":
        Path(program).write_bytes(b"version 2")
    if mode == "edited":
        Path(source).write_text(Path(source).read_text() + "** a note")
    words = [line.split() for line in Path(source).read_text().splitlines() if line.split()]
    value = {w[0]: w[1] for w in words if len(w) == 2}
    n = sum(w[0] == "DISCCART" for w in words)
    hours = [line.split() for line in Path(value["SURFFILE"]).read_text().splitlines()[1:]]
    dates = [((int(y) % 100 * 100 + int(m)) * 100 + int(d)) * 100 + int(h) for y, m, d, _, h in (f[:5] for f in hours)]

    # Where the program works, and whether another process would find a run in place meanwhile.
    work = Path.cwd()
    target = work.with_name(work.name.removesuffix(".staging"))
    Path(program).with_name("seen.json").write_text(json.dumps([work.name, target.exists()]))

    if mode == "hang":
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        Path(program).with_name("child.txt").write_text(str(child.pid))
        time.sleep(60)
    if mode == "short":
        dates = dates[:-1]
    for k, w in enumerate(w for w in words if w[0] == "POSTFILE"):
        with open(w[-1], "wb") as out:
            for i, date in enumerate(dates):
                if mode == "shift" and i == 7:
                    date += 50  # an hour of the day that does not exist
                values = [100.0 * k + i + j / 10 for j in range(n)]
                if mode == "nan" and i == 7:
                    values[1] = float("nan")
                body = struct.pack(f"<ii8s{n}d", date, 1, w[2].encode().ljust(8), *values)
                out.write(struct.pack("<i", len(body)) + body + struct.pack("<i", len(body)))
    for w in words:
        if w[0] == "PLOTFILE":
            places = [f" {v[1]} {v[2]}" for v in words if v[0] == "DISCCART"]
            if mode == "order":
                places.reverse()
            if mode == "plot":
                places.pop()
            rows = [f"{place} 1.5 ALL\n" for place in places]
            last = {"cut": " 1", "narrow": " 1.5\n", "nan": " NaN ALL\n"}
            if mode in last:
                rows[-1] = places[-1] + last[mode]
            Path(w[-1]).write_text("* header\n" + "".join(rows))
    Path(value["ERRORFIL"]).write_text(f" MX I440  5  CHKCLM: Calm Hour Identified at 20{dates[4]:08d}\n")
    calm = 2 if mode == "lost" else 1
    Path(value["SUMMFILE"]).write_text(
        f" A Total of {len(dates)} Hours Were Processed\n A Total of {calm} Calm Hours Identified\n"
        " A Total of 0 Missing Hours Identified ( 0.00 Percent)\n"
    )
    if mode == "silent":
        Path(listing).write_text("no message\n")
    elif mode == "unsuccessful":
        Path(listing).write_text(" AERMOD Finishes UN-successfully\n")
    else:
        Path(listing).write_text(" AERMOD Finishes Successfully\n" + (" FATAL ERROR while closing\n" if mode == "late" else ""))
    if mode == "relapse":
        Path(listing).write_text(" AERMOD Finishes Successfully\n FATAL ERROR\n AERMOD Finishes Successfully\n")
    print("forrtl: severe (38): error during write" if mode == "console" else "+Now Processing Output Options", flush=True)
    if mode == "crash":
        os.kill(os.getpid(), 9) if os.name == "posix" else os._exit(0xC0000005 - 2**32)
""")


class Case:
    """A work folder with two days of meteorology and the stand-in program."""

    def __init__(self, root):
        self.program = root / "_tools" / "aermod" / "aermod.exe"
        self.program.parent.mkdir(parents=True)
        self.program.write_bytes(b"version 1")
        self.script = root / "fake_aermod.py"
        self.script.write_text(FAKE_AERMOD, encoding="utf-8")
        self.work = config.WORK / "aermod" / "case"
        self.mode("good")
        self.program.with_name("starts.txt").write_text("")
        self.met(HOURS)

    def mode(self, name):
        self.program.with_name("mode.txt").write_text(name)

    def met(self, hours, wind=2.0):
        folder = config.WORK / "aermet" / "syn"
        folder.mkdir(parents=True, exist_ok=True)
        rows = [f"2031 1 {k // 24 + 1} {k // 24 + 1} {k % 24 + 1} {wind}" for k in range(hours)]
        (folder / "syn.sfc").write_text("\n".join(["header", *rows]) + "\n")
        (folder / "syn.pfl").write_text("\n".join(rows) + "\n")

    def run(self, **changes):
        given = {"met_tag": "syn", "sources": SOURCES, "receptor_rows": RECEPTORS, "building": False} | changes
        aermod.unit_run("case", **given)

    @property
    def starts(self):
        return len(self.program.with_name("starts.txt").read_text())

    @property
    def record(self):
        return json.loads((self.work / runs.RECORD).read_text())

    def entry(self, **changes):
        """Register a run of the case as an earlier session would have left it."""
        dead = {"pid": 2**22 + 1, "started": 1}
        folder = str(self.work) + ".staging"
        path = config.WORK / "processes" / "aermod-case.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"folder": folder, "command": ["aermod.exe"], "session": dead, "program": dead} | changes)
        )
        return path


@pytest.fixture
def case(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "WORK", tmp_path / "_work")
    monkeypatch.setattr(config, "TOOLS", tmp_path / "_tools")
    monkeypatch.setitem(config.load("runs")["placement"], "wait_s", 0.01)
    made = Case(tmp_path)
    start = subprocess.Popen

    def popen(command, **options):
        if str(command[0]).endswith("aermod.exe"):
            (made.registered,) = (json.loads(p.read_text()) for p in (config.WORK / "processes").glob("*.json"))
            command = [sys.executable, "-I", "-S", str(made.script), *command]
        return start(command, **options)

    monkeypatch.setattr(runs.subprocess, "Popen", popen)
    # The two days of the synthetic meteorology are not the model years of the case.
    monkeypatch.setattr(met, "_check_output", lambda folder, tag: {})
    return made


def finished(folder):
    """True when a folder holds a record and every file in it is as the run left it."""
    return runs._damage(folder, runs._read_json(folder / runs.RECORD)) is None


def contents(folder):
    return {p.name: p.read_bytes() for p in folder.iterdir()}


# ------------------------------------------------------------------ a clean run


def test_clean_run_is_checked_recorded_and_put_in_place(case):
    case.run()
    unit = aermod.load_unit("case")
    assert unit["chi"].keys() == {"A", "B"}
    assert unit["chi"]["B"].shape == (HOURS, len(RECEPTORS))
    assert unit["chi"]["B"][5, 2] == np.float32(105.2)
    assert unit["flags"][0].nonzero()[0].tolist() == [4]
    record = case.record
    assert record["facts"] == {"outcome": "completed", "hours": HOURS, "receptors": 3, "sources": 2}
    assert set(record["key"]["inputs"]) == {"aermod.inp", "receptors.csv", "syn.pfl", "syn.sfc"}
    assert record["key"]["programs"] == {"aermod.exe": runs.sha256(case.program)}
    assert set(record["files"]) == {p.name for p in case.work.iterdir()} - {runs.RECORD}
    assert finished(case.work)
    assert [p.name for p in case.work.parent.iterdir()] == ["case"]


def test_run_is_registered_before_it_starts_and_hidden_until_it_is_done(case):
    case.run()
    assert json.loads(case.program.with_name("seen.json").read_text()) == ["case.staging", False]
    entry = case.registered
    assert entry["state"] == "starting"
    assert entry["folder"] == str(case.work) + ".staging"
    assert entry["command"][0] == str(case.program)
    assert entry["session"]["pid"] == os.getpid()
    assert entry["limit_s"] == config.load("runs")["limits_s"]["aermod"]
    assert not list((config.WORK / "processes").glob("*.json"))


def test_process_number_is_registered_while_the_program_runs(case, monkeypatch):
    seen = []
    wait = runs.Run.wait

    def watched(run):
        seen.append((json.loads(run.entry.read_text()), run.process.pid))
        return wait(run)

    monkeypatch.setattr(runs.Run, "wait", watched)
    case.run()
    ((entry, pid),) = seen
    assert entry["state"] == "running"
    assert entry["program"]["pid"] == pid


def test_record_is_there_when_the_folder_moves_into_place(case, monkeypatch):
    moved = []
    rename = Path.rename

    def watched(path, target):
        moved.append((path.name, Path(target).name, (path / runs.RECORD).exists()))
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", watched)
    case.run()
    assert moved == [("case.staging", "case", True)]
    # The run it replaces leaves its place in one step as well.
    case.met(HOURS, wind=3.0)
    case.run()
    assert moved[1:] == [("case", "case.discarded", True), ("case.staging", "case", True)]
    assert [p.name for p in case.work.parent.iterdir()] == ["case"]


# ------------------------------------------------------------- reuse and the key


def test_matching_run_is_used_again(case):
    case.run()
    before = contents(case.work)
    case.run()
    assert case.starts == 1
    assert contents(case.work) == before


def test_changed_input_runs_again(case):
    case.run()
    case.met(HOURS, wind=3.0)
    case.run()
    assert case.starts == 2
    assert b"3.0" in (case.work / "syn.sfc").read_bytes()
    case.run(urban_population=1000)
    assert case.starts == 3


def test_changed_receptor_label_runs_again(case):
    case.run()
    case.run(receptor_rows=[*RECEPTORS[:2], RECEPTORS[2] | {"kind": "discrete R1"}])
    assert case.starts == 2


def test_changed_program_runs_again(case):
    case.run()
    case.program.write_bytes(b"version 2")
    case.run()
    assert case.starts == 2


def test_changed_code_runs_again(case, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    case.run()
    monkeypatch.setattr(aermod, "CODE", "other")
    case.run()
    assert case.starts == 2
    assert "run again, because code changed" in caplog.text


def test_code_version_follows_the_code_and_not_its_layout(tmp_path):
    source = tmp_path / "part.py"
    source.write_text("x = 1\n")
    first = runs.code_version(source)
    source.write_text('"""A docstring."""\n# a comment\nx = (\n    1\n)\n')
    assert runs.code_version(source) == first
    source.write_text("x = 2\n")
    assert runs.code_version(source) != first


def test_calpuff_step_compares_with_a_base_run_of_the_present_case(monkeypatch):
    class Reached(Exception):
        pass

    order = []

    def load(tag):
        order.append(tag)
        raise Reached

    monkeypatch.setattr(sensitivity, "model_run", lambda tag, sources: order.append((tag, len(sources))))
    monkeypatch.setattr(aermod, "load_unit", load)
    with pytest.raises(Reached):
        calpuff.build()
    loads = (sensitivity.base_load(), sensitivity.cases()["test_load"]["load_percent"])
    assert order == [("sens_base", len(sensitivity.sources(loads=loads))), "sens_base"]


def test_sensitivity_run_follows_its_inputs(case, monkeypatch):
    monkeypatch.setattr(sensitivity, "near_receptors", lambda: RECEPTORS)
    given = {"met_tag": "syn", "sources": SOURCES, "building": False}
    sensitivity.model_run("case", **given)
    sensitivity.model_run("case", **given)
    assert case.starts == 1
    case.met(HOURS, wind=3.0)
    sensitivity.model_run("case", **given)
    assert case.starts == 2


# --------------------------------------------------------------- damaged output


def test_partial_output_without_a_record_is_not_used(case):
    case.work.mkdir(parents=True)
    np.save(case.work / "chi_A.npy", np.zeros((10, 3), dtype=np.float32))
    np.save(case.work / "hour_flags.npy", np.zeros((2, 10), dtype=bool))  # the last file a run writes
    case.run()
    assert case.starts == 1
    assert aermod.load_unit("case")["chi"]["A"].shape == (HOURS, 3)
    aside = config.WORK / "unrecorded" / "aermod" / "case"
    assert {p.name for p in aside.iterdir()} == {"chi_A.npy", "hour_flags.npy"}


def test_second_folder_without_a_record_does_not_replace_the_first(case):
    for text in ("first", "second"):
        case.work.mkdir(parents=True)
        (case.work / "old.txt").write_text(text)
        runs.discard(case.work)
    aside = config.WORK / "unrecorded" / "aermod"
    assert [(aside / name / "old.txt").read_text() for name in ("case", "case_2")] == ["first", "second"]


def test_file_added_by_hand_is_not_deleted(case):
    case.run()
    (case.work / "notes.txt").write_text("mine")
    case.met(HOURS, wind=3.0)
    case.run()
    assert finished(case.work)
    assert (config.WORK / "unrecorded" / "aermod" / "case" / "notes.txt").read_text() == "mine"


def test_reader_of_a_direct_run_refuses_a_damaged_one(case, caplog):
    work, _ = direct_run(case)
    assert aermod.finished(work)
    assert not aermod.finished(work.with_name("other"))
    plot = work / "plot.plt"
    whole = plot.read_bytes()
    plot.write_bytes(whole[:-3])
    with pytest.raises(runs.RunError, match=r"plot\.plt has changed"):
        aermod.finished(work)
    (work / runs.RECORD).unlink()
    with pytest.raises(runs.RunError, match="is cut short"):
        aermod.finished(work)
    plot.write_bytes(whole)
    assert aermod.finished(work)
    assert "no completion record" in caplog.text


def test_check_steps_refuse_a_damaged_direct_run(case):
    assert not checks._finished("check")
    work, _ = direct_run(case)
    assert checks._finished("check")
    (work / "plot.plt").unlink()
    with pytest.raises(runs.RunError):
        checks._finished("check")


def test_file_that_another_program_holds_does_not_discard_the_run(case, monkeypatch):
    case.run()
    before = contents(case.work)

    def held(folder):
        raise PermissionError(folder / "summary.txt")

    with monkeypatch.context() as patch:
        patch.setattr(aermod, "_check_unit", held)
        with pytest.raises(PermissionError):
            case.run()
    assert contents(case.work) == before
    # The record itself is held at the first look and free at the next.
    read, looks = Path.read_text, []

    def read_text(path, **options):
        if path == case.work / runs.RECORD:
            looks.append(path)
            if len(looks) == 1:
                raise PermissionError(path)
        return read(path, **options)

    monkeypatch.setattr(Path, "read_text", read_text)
    with pytest.raises(PermissionError):
        case.run()
    assert contents(case.work) == before
    assert case.starts == 1


def test_folder_in_the_place_of_a_recorded_file_is_not_deleted(case):
    case.run()
    (case.work / "chi_A.npy").unlink()
    (case.work / "chi_A.npy").mkdir()
    (case.work / "chi_A.npy" / "notes.txt").write_text("mine")
    case.run()
    assert (config.WORK / "unrecorded" / "aermod" / "case" / "chi_A.npy" / "notes.txt").read_text() == "mine"


def test_response_of_a_source_that_is_not_in_the_run_is_noticed(case):
    case.run()
    shutil.copyfile(case.work / "chi_A.npy", case.work / "chi_X.npy")
    with pytest.raises(runs.RunError, match=r"chi_X\.npy did not come from the run"):
        aermod.load_unit("case")
    rewrite_record(case, "chi_X.npy")
    case.run()
    assert case.starts == 2
    assert aermod.load_unit("case")["chi"].keys() == {"A", "B"}


def rewrite_record(case, *added):
    """Make the record agree with the files as they are now, so that only the output check can object."""
    record = case.record
    record["files"] = {
        n: {"bytes": (case.work / n).stat().st_size, "sha256": runs.sha256(case.work / n)}
        for n in [*record["files"], *added]
    }
    (case.work / runs.RECORD).write_text(json.dumps(record))


def test_truncated_output_is_caught_by_the_hours(case, caplog):
    caplog.set_level(logging.INFO)
    case.run()
    np.save(case.work / "chi_B.npy", np.load(case.work / "chi_B.npy")[:-6])
    rewrite_record(case)
    assert finished(case.work)
    case.run()
    assert case.starts == 2
    assert "chi_B.npy has the shape (42, 3), not (48, 3)" in caplog.text


def test_file_cut_short_is_caught_by_the_output_check(case):
    case.run()
    path = case.work / "chi_B.npy"
    path.write_bytes(path.read_bytes()[:-8])
    rewrite_record(case)
    case.run()
    assert case.starts == 2


def test_changed_value_is_caught_by_the_record(case, caplog):
    caplog.set_level(logging.INFO)
    case.run()
    data = np.load(case.work / "chi_B.npy")
    data[0, 0] += 1
    np.save(case.work / "chi_B.npy", data)
    assert not finished(case.work)
    case.run()
    assert case.starts == 2
    assert "chi_B.npy has changed since the run" in caplog.text


@pytest.mark.parametrize(
    ("name", "text"),
    [("dates.npy", ""), ("syn.sfc", "header\n2031 1\n"), ("syn.sfc", ""), ("summary.txt", "")],
)
def test_output_that_cannot_be_read_is_replaced(case, name, text):
    case.run()
    (case.work / name).write_text(text)
    rewrite_record(case)
    case.run()
    assert case.starts == 2
    assert finished(case.work)


@pytest.mark.parametrize("text", ["", "{", "[]", "{}", '{"key": 1, "files": {"aermod.out": 1}}'])
def test_unreadable_record_is_not_a_record(case, text):
    case.run()
    (case.work / runs.RECORD).write_text(text)
    with pytest.raises(runs.RunError, match="cannot be used"):
        aermod.load_unit("case")
    case.run()
    assert case.starts == 2
    if "files" not in text:
        assert (config.WORK / "unrecorded" / "aermod" / "case" / "chi_A.npy").exists()


def test_reader_refuses_output_that_lost_a_part(case):
    case.run()
    path = case.work / "chi_B.npy"
    path.write_bytes(path.read_bytes()[:-8])
    with pytest.raises(runs.RunError, match=r"chi_B\.npy has changed"):
        aermod.load_unit("case")


def test_reader_refuses_a_conversion_that_was_cut_short(case):
    case.run()
    (case.work / runs.RECORD).unlink()
    (case.work / "post_B.bin").write_bytes(b"half")
    with pytest.raises(runs.RunError, match="not converted to the end"):
        aermod.load_unit("case")
    (case.work / "post_B.bin").unlink()
    np.save(case.work / "chi_B.npy", np.zeros((10, 3), dtype=np.float32))
    with pytest.raises(runs.RunError, match="has the shape"):
        aermod.load_unit("case")


def test_reader_refuses_a_run_with_other_meteorology(case):
    case.run()
    case.met(HOURS, wind=3.0)
    with pytest.raises(runs.RunError, match=r"syn\.sfc has changed since the AERMOD run case was made"):
        aermod.load_unit("case")
    case.run()
    aermod.load_unit("case")


def test_reader_warns_about_output_without_a_record(case, caplog):
    case.run()
    (case.work / runs.RECORD).unlink()
    aermod.load_unit("case")
    assert "no completion record" in caplog.text


@pytest.mark.parametrize("name", ["chi_B.npy", "syn.pfl", "syn.sfc", "aermod.out"])
def test_reader_refuses_a_folder_without_a_record_that_lacks_a_file(case, name):
    case.run()
    (case.work / runs.RECORD).unlink()
    (case.work / name).unlink()
    with pytest.raises(runs.RunError):
        aermod.load_unit("case")


def test_reader_refuses_a_response_that_is_not_a_number(case):
    case.run()
    (case.work / runs.RECORD).unlink()
    values = np.load(case.work / "chi_B.npy")
    values[3, 1] = np.nan
    np.save(case.work / "chi_B.npy", values)
    with pytest.raises(runs.RunError, match=r"chi_B\.npy holds values that are not numbers"):
        aermod.load_unit("case")


def test_reader_needs_the_meteorology_that_the_input_names(case):
    case.run()
    (case.work / runs.RECORD).unlink()
    (case.work / "syn.pfl").rename(case.work / "other.pfl")
    with pytest.raises(runs.RunError, match=r"no profile file syn\.pfl"):
        aermod.load_unit("case")
    (case.work / "syn.pfl").write_text("")
    with pytest.raises(runs.RunError, match=r"no profile file syn\.pfl"):
        aermod.load_unit("case")
    (case.work / "other.pfl").replace(case.work / "syn.pfl")
    (case.work / "syn.sfc").rename(case.work / "other.sfc")
    with pytest.raises(runs.RunError, match=r"syn\.sfc"):
        aermod.load_unit("case")


def test_reader_passes_on_what_its_own_check_finds(case):
    case.run()

    with pytest.raises(runs.RunError, match="there is no run in"):
        runs.require(case.work.with_name("other"), aermod._check_unit)

    def refuse(folder):
        raise ValueError("the case has more hours now")

    with pytest.raises(runs.RunError, match="more hours now"):
        runs.require(case.work, refuse)


def test_postfile_of_another_averaging_period_is_refused(tmp_path):
    body = struct.pack("<ii8s3d", 31010124, 24, b"ALL", 1.0, 2.0, 3.0)
    marker = struct.pack("<i", len(body))
    (tmp_path / "post.bin").write_bytes(marker + body + marker)
    with pytest.raises(ValueError, match="not 1-hour averages"):
        aermod.read_postfile(tmp_path / "post.bin", 3)


def test_direct_run_without_its_program_keeps_the_earlier_output(case):
    work, _ = direct_run(case)
    (work / runs.RECORD).unlink()
    before = contents(work)
    case.program.unlink()
    with pytest.raises(FileNotFoundError, match=r"aermod\.exe"):
        direct_run(case)
    assert contents(work) == before


def test_reader_refuses_a_changed_value(case):
    case.run()
    data = np.load(case.work / "chi_B.npy")
    data[0, 0] += 1
    np.save(case.work / "chi_B.npy", data)
    with pytest.raises(runs.RunError, match=r"chi_B\.npy has changed"):
        aermod.load_unit("case")


# ------------------------------------------------------------------- failed runs


@pytest.mark.parametrize(
    ("mode", "message"),
    [
        ("silent", "did not report"),
        ("unsuccessful", "did not report"),
        ("late", 'reported "fatal error" although'),
        ("console", 'reported "forrtl" although'),
        ("relapse", 'reported "fatal error" although'),
        ("crash", "crashed with exit code"),
        ("upgrade", "replaced during the run"),
        ("edited", r"the input aermod\.inp was changed during the run"),
        ("short", "processed 47 hours"),
        ("shift", "are not the 48 hours of the surface file"),
        ("nan", r"chi_A\.npy holds values that are not numbers"),
        ("lost", "AERMOD counted \\[2, 0\\]"),
    ],
)
def test_failed_run_leaves_nothing_in_place(case, mode, message):
    case.run()
    case.met(HOURS, wind=3.0)
    case.mode(mode)
    with pytest.raises(runs.RunError, match=message):
        case.run()
    assert not case.work.exists()
    failed = case.work.with_name("case.failed")
    assert (failed / "aermod.out").exists()
    assert not (failed / runs.RECORD).exists()
    case.mode("good")
    case.run()
    assert finished(case.work)
    assert not failed.exists()


def when_it_hangs(case, monkeypatch, act):
    """Do something to the run once the stand-in and its child are running, however long their start takes."""
    case.mode("hang")
    wait = runs.Run.wait

    def watched(run):
        child = case.program.with_name("child.txt")
        while not (child.exists() and child.read_text()) and run.process.poll() is None:
            time.sleep(0.05)
        act(run)
        return wait(run)

    monkeypatch.setattr(runs.Run, "wait", watched)


@pytest.mark.parametrize("cause", ["limit", "interrupt"])
def test_stopped_run_ends_its_program_and_its_children(case, monkeypatch, cause):
    stopped = []

    def act(run):
        stopped.append(run.process)
        if cause == "interrupt":
            raise KeyboardInterrupt
        run.began -= run.limit_s

    when_it_hangs(case, monkeypatch, act)
    expected = (runs.RunError, "time limit") if cause == "limit" else (KeyboardInterrupt, None)
    with pytest.raises(expected[0], match=expected[1]):
        case.run()
    assert not case.work.exists()
    assert stopped[0].poll() is not None
    child = int(case.program.with_name("child.txt").read_text())
    for _ in range(100):  # the system may take a moment to clear a stopped process
        if runs._start_time(child) is None:
            break
        time.sleep(0.05)
    assert runs._start_time(child) is None
    assert not list((config.WORK / "processes").glob("*.json"))


# -------------------------------------------------------------- interrupted runs


def test_interrupted_session_leaves_nothing_that_is_used(case, caplog):
    staging = case.work.with_name("case.staging")
    staging.mkdir(parents=True)
    (staging / "left.bin").write_bytes(b"half")
    entry = case.entry()
    case.run()
    assert "was interrupted" in caplog.text
    assert finished(case.work)
    assert not (case.work / "left.bin").exists()
    assert not staging.exists()
    assert not entry.exists()


def test_program_that_outlives_its_session_is_found(case):
    survivor = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        entry = case.entry(program=runs._identity(survivor.pid))
        with pytest.raises(runs.RunError, match=f"still runs in .* as process {survivor.pid}"):
            case.run()
        assert entry.exists()
    finally:
        survivor.kill()
        survivor.wait()
    case.run()
    assert finished(case.work)


def test_session_that_ended_while_it_started_a_program_is_reported(case):
    entry = case.entry(state="starting", program=None)
    with pytest.raises(runs.RunError, match=r"ended while it started aermod\.exe in .*case\.staging"):
        case.run()
    assert case.starts == 0
    entry.unlink()
    case.run()
    assert finished(case.work)


def test_interrupted_run_is_taken_over_by_one_session_only(case, monkeypatch):
    monkeypatch.setitem(config.load("runs")["placement"], "attempts", 1000)
    case.entry()
    alive = runs._alive

    def slowly(process):
        time.sleep(0.05)  # leaves the others time to read the same entry
        return alive(process)

    monkeypatch.setattr(runs, "_alive", slowly)
    outcomes = []

    def claim():
        try:
            outcomes.append(runs._claim(case.work).name)
        except runs.RunError as error:
            outcomes.append("under way" if "under way" in str(error) else str(error))

    threads = [threading.Thread(target=claim) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(outcomes) == ["aermod-case.json", "under way", "under way", "under way"]


def test_interrupt_while_a_program_starts_keeps_its_entry(case, monkeypatch):
    def interrupted(command, **options):
        raise KeyboardInterrupt

    monkeypatch.setattr(runs.subprocess, "Popen", interrupted)
    with pytest.raises(KeyboardInterrupt):
        case.run()
    (entry,) = (config.WORK / "processes").glob("*.json")
    assert json.loads(entry.read_text())["state"] == "starting"
    assert case.work.with_name("case.staging").exists()


def test_program_that_cannot_start_leaves_no_entry(case, monkeypatch):
    def missing(command, **options):
        raise FileNotFoundError(command[0])

    monkeypatch.setattr(runs.subprocess, "Popen", missing)
    with pytest.raises(FileNotFoundError):
        case.run()
    assert not list((config.WORK / "processes").glob("*.json"))
    assert case.work.with_name("case.failed").exists()


def test_program_that_ended_before_it_was_registered_does_not_count(case, monkeypatch):
    ended = subprocess.Popen([sys.executable, "-c", ""])
    ended.wait()
    monkeypatch.setattr(runs, "_start_time", lambda pid: None if pid == ended.pid else 7)
    case.entry(program=runs._identity(ended.pid) | {"pid": os.getpid()})
    case.run()
    assert finished(case.work)


def test_process_number_taken_by_another_program_does_not_count(case):
    here = runs._identity(os.getpid())
    case.entry(program=here | {"started": here["started"] + 1})
    case.run()
    assert finished(case.work)


def test_two_sessions_do_not_run_the_same_folder(case):
    case.entry(session=runs._identity(os.getpid()))
    with pytest.raises(runs.RunError, match="under way"):
        case.run()
    assert case.starts == 0


# ------------------------------------------------------------- the direct checks


def prepare(work):
    aermod.stage_met(work, "syn")
    aermod.write_input(
        work / "aermod.inp",
        "direct",
        SOURCES,
        {"A": 1.0, "B": 2.0},
        None,
        {"ALL": ["A", "B"]},
        tables=["   PLOTFILE  1 ALL FIRST plot.plt"],
        met_tag="syn",
        receptor_rows=RECEPTORS,
    )


def direct_run(case, tag="check", repeat=False):
    work = config.WORK / "aermod" / tag
    return work, aermod.prepared_run(work, prepare, repeat)


def test_direct_run_is_recorded_in_its_own_folder(case):
    work, line = direct_run(case)
    assert line == "AERMOD finished successfully"
    assert finished(work)
    assert set(json.loads((work / runs.RECORD).read_text())["key"]["inputs"]) == {"aermod.inp", "syn.pfl", "syn.sfc"}
    direct_run(case, repeat=True)
    assert case.starts == 2


def test_direct_run_does_not_pass_on_the_output_of_an_earlier_one(case):
    work, _ = direct_run(case)
    case.mode("dead")
    with pytest.raises(runs.RunError, match=r"wrote no aermod\.out"):
        direct_run(case, repeat=True)
    assert not work.exists()
    assert not aermod.finished(work)


def test_prepared_run_follows_its_inputs_and_keeps_older_output(case):
    work = config.WORK / "aermod" / "check"
    work.mkdir(parents=True)
    (work / "aermod.out").write_text("AERMOD Finishes Successfully")
    assert aermod.prepared_run(work, prepare) == "AERMOD finished successfully"
    assert (config.WORK / "unrecorded" / "aermod" / "check" / "aermod.out").exists()
    assert aermod.prepared_run(work, prepare) == "finished run kept"
    assert case.starts == 1
    assert aermod.prepared_run(work, prepare, repeat=True) == "AERMOD finished successfully"
    case.met(HOURS, wind=3.0)
    aermod.prepared_run(work, prepare)
    assert case.starts == 3


@pytest.mark.parametrize(
    ("mode", "message"),
    [
        ("plot", "holds 2 receptors, not 3"),
        ("order", "does not hold the receptors of the input file in their order"),
        ("cut", "is cut short"),
        ("narrow", "is cut short"),
        ("nan", "is cut short"),
    ],
)
def test_direct_run_with_a_short_plot_file_gets_no_record(case, mode, message):
    case.mode(mode)
    with pytest.raises(runs.RunError, match=message):
        direct_run(case)
    failed = config.WORK / "aermod" / "check.failed"
    assert (failed / "aermod.out").exists()
    assert not (failed / runs.RECORD).exists()
    assert not aermod.finished(failed.with_name("check"))


# ------------------------------------------------------------ the other programs


STOP = "In SQRT(x), x.lt.0.0\n Error occurs at or near line 1 of _psim_\n Called from or near line 2 of _risewind_\n"


def calpuff_folder(root, written, log, listing="  End of run -- Clock time: 04:58:02\n"):
    """A CALPUFF folder of two receptors and four hours, with a concentration file of ``written`` hours."""

    def framed(body):
        return struct.pack("<i", len(body)) + body + struct.pack("<i", len(body))

    head = [b"title", struct.pack("<i", 1), b" " * 132, *([b"header"] * calpuff.HEADER_AFTER_COMMENTS)]
    hours = []
    for k in range(written):
        clock = struct.pack("<8i", 2031, 1, k, 0, 2031, 1, k + 1, 0)
        hours += [clock, b" " * 32, calpuff.species().encode().ljust(15) + struct.pack("<2f", 1e-6 * k, 2e-6)]
    (root / "CPUF.CON").write_bytes(b"".join(map(framed, head + hours)))
    balance = [f"2031 1 {k + 1} {calpuff.species()}" + " 1.0" * 8 for k in range(written)]
    (root / "MASSBAL.DAT").write_text("\n".join(["header", *balance]) + "\n")
    (root / "run.log").write_text(log)
    (root / "CPUF.LST").write_text(listing)


@pytest.mark.parametrize(
    ("written", "log", "listing", "outcome"),
    [
        (4, "TERMINATION PHASE", "  End of run -- Clock time: 04:58:02\n", "completed"),
        (3, STOP, "", "stopped"),
    ],
)
def test_calpuff_run_is_read_as_it_ended(tmp_path, written, log, listing, outcome):
    calpuff_folder(tmp_path, written, log, listing)
    calpuff._store_hours(tmp_path, (2031, 1, 1), 4, 2, 0, may_stop=True)
    assert calpuff._check_run(tmp_path, (2031, 1, 1), 4, 2, may_stop=True) == {
        "outcome": outcome,
        "hours": 4,
        "hours_written": written,
        "receptors": 2,
    }
    rows = (tmp_path / "MASSBAL.DAT").read_text().splitlines()
    # The last hour is lost, is replaced by the hour before it or by a later one, or is there twice, the hours are
    # out of order, or a mass is not a number.
    late, bad = rows[-1].replace(f"2031 1 {written} ", "2031 1 9 "), rows[-1].replace("1.0", "NaN", 1)
    wrongs = [[], [rows[-2]], [late], [rows[-1], rows[-1]], [bad]]
    for wrong in [
        *([*rows[:-1], *end] for end in wrongs),
        [rows[0], *rows[:0:-1]],
        [row.replace("2031 1 ", "2031 2 ") for row in rows],
    ]:
        (tmp_path / "MASSBAL.DAT").write_text("\n".join(wrong))
        with pytest.raises(runs.RunError, match=f"does not hold each of the {written} hours"):
            calpuff._check_run(tmp_path, (2031, 1, 1), 4, 2, may_stop=True)
    (tmp_path / "MASSBAL.DAT").write_text("\n".join(rows))
    (tmp_path / "MASSBAL.DAT").write_text("\n".join(rows).replace("2031 1 1 ", "2030 366 1 "))  # 2030 has 365 days
    with pytest.raises(ValueError, match="day 366 is not in year 2030"):
        calpuff._check_run(tmp_path, (2031, 1, 1), 4, 2, may_stop=True)
    (tmp_path / "MASSBAL.DAT").write_text("\n".join(rows))
    conc = np.load(tmp_path / "conc.npy")
    np.save(tmp_path / "conc.npy", np.where(np.arange(4)[:, None] == 1, np.inf, conc))
    with pytest.raises(runs.RunError):
        calpuff._check_run(tmp_path, (2031, 1, 1), 4, 2, may_stop=True)
    np.save(tmp_path / "conc.npy", np.load(tmp_path / "conc.npy")[:-1])
    with pytest.raises(runs.RunError, match="has the shape"):
        calpuff._check_run(tmp_path, (2031, 1, 1), 4, 2, may_stop=True)


@pytest.mark.parametrize(
    ("written", "log", "listing", "may_stop", "message"),
    [
        (3, "COMPUTATIONAL PHASE", "", True, "wrote 3 of 4 hours"),
        (3, STOP, "", False, "wrote 3 of 4 hours"),  # the stop is known for the PRIME option only
        (0, STOP, "", True, "wrote 0 of 4 hours"),
        (4, "COMPUTATIONAL PHASE", "", True, "did not report"),
        (4, STOP, "  End of run\n", True, "although"),
    ],
)
def test_interrupted_calpuff_run_is_an_error(tmp_path, written, log, listing, may_stop, message):
    calpuff_folder(tmp_path, written, log, listing)
    with pytest.raises(runs.RunError, match=message):
        calpuff._store_hours(tmp_path, (2031, 1, 1), 4, 2, 0, may_stop)


def write_met(root, drop=None, tag="t"):
    """The files AERMET writes for the model years of the case, with one hour left out on request."""
    hours = [
        (y, m, d, h)
        for y in config.site()["meteorology"]["years"]
        for m in range(1, 13)
        for d in range(1, met.calendar.monthrange(y, m)[1] + 1)
        for h in range(1, 25)
    ]
    (root / f"{tag}.msg").write_text("messages")
    (root / f"{tag}.rpt").write_text(" AERMET FINISHED SUCCESSFULLY\n")
    (root / "run.log").write_text("")
    for suffix, columns in [("sfc", len(met.SFC_COLUMNS) - 5), ("pfl", met.PFL_COLUMNS - 4)]:
        values = " 0.0" * columns
        yday = [f" {met.dt.date(y, m, d).timetuple().tm_yday}" if suffix == "sfc" else "" for y, m, d, _ in hours]
        rows = [f"{y} {m} {d}{yday[k]} {h}{values}" for k, (y, m, d, h) in enumerate(hours) if (suffix, k) != drop]
        (root / f"{tag}.{suffix}").write_text("\n".join((["header"] if suffix == "sfc" else []) + rows) + "\n")
    return len(hours)


def test_aermet_output_has_every_hour_in_order(tmp_path):
    n = write_met(tmp_path)
    assert met._check_output(tmp_path, "t") == {"outcome": "completed", "hours": n}
    write_met(tmp_path, drop=("pfl", 100))
    with pytest.raises(runs.RunError, match=rf"t\.pfl holds {n - 1} hours"):
        met._check_output(tmp_path, "t")
    write_met(tmp_path)
    lines = (tmp_path / "t.sfc").read_text().splitlines()
    lines[50], lines[51] = lines[51], lines[50]
    (tmp_path / "t.sfc").write_text("\n".join(lines))
    with pytest.raises(runs.RunError, match="record 50 begins with"):
        met._check_output(tmp_path, "t")
    lines[50], lines[51] = lines[51], lines[50]
    for column, value in [
        (0, "1921"),
        (0, "0021"),
        (0, "21"),
        (0, "+2021"),
        (3, "99"),
    ]:  # the year, the day of the year
        wrong = lines[50].split()
        wrong[column] = value
        (tmp_path / "t.sfc").write_text("\n".join([*lines[:50], " ".join(wrong), *lines[51:]]))
        with pytest.raises(runs.RunError, match="record 50 begins with"):
            met._check_output(tmp_path, "t")
    for name in ("t.sfc", "t.pfl"):  # every record without its last value
        write_met(tmp_path)
        lines = (tmp_path / name).read_text().splitlines()
        (tmp_path / name).write_text("\n".join(line.rpartition(" ")[0] for line in lines))
        with pytest.raises(runs.RunError, match=f"{name} has no records, or records that are cut short"):
            met._check_output(tmp_path, "t")
    write_met(tmp_path)
    (tmp_path / "t.msg").write_text("")
    with pytest.raises(runs.RunError, match=r"no t\.msg"):
        met._check_output(tmp_path, "t")


def test_aerscreen_output_reaches_the_longest_distance(tmp_path, monkeypatch):
    kept = next((config.MODELS / "aerscreen").iterdir()) / "AERSCREEN.OUT"
    text = kept.read_text(encoding="ascii")
    (tmp_path / "aerscreen.log").write_text(" AERSCREEN Finished Successfully\n With no errors or warnings\n")
    (tmp_path / "transcript.txt").write_text("")
    (tmp_path / "AERSCREEN.OUT").write_text(text)
    with pytest.raises(runs.RunError, match=r"no aerscreen\.inp"):
        aerscreen._check_output(tmp_path)
    (tmp_path / "aerscreen.inp").write_text("answers")
    before, _, after = text.rpartition("AMBIENT BOUNDARY")
    (tmp_path / "AERSCREEN.OUT").write_text(before + "AMBIENT BOUNDARY" + after[:6])  # within the first value
    with pytest.raises(runs.RunError, match="is cut short"):
        aerscreen._check_output(tmp_path)
    (tmp_path / "AERSCREEN.OUT").write_text(text)
    assert aerscreen._check_output(tmp_path)["outcome"] == "completed"
    with monkeypatch.context() as patch:  # AERSCREEN is given whole metres
        patch.setitem(config.site()["receptors"], "grids", [[aerscreen._probe_distance() + 0.4, 100]])
        assert aerscreen._check_output(tmp_path)["outcome"] == "completed"
    cut = text[: text.index("AERSCREEN AUTOMATED DISTANCES") + 2000]
    (tmp_path / "AERSCREEN.OUT").write_text(cut)
    with pytest.raises(runs.RunError, match="do not reach"):
        aerscreen._check_output(tmp_path)
    (tmp_path / "AERSCREEN.OUT").write_text(text.replace("FLAT TERRAIN  ", "TERRAIN  "))
    with pytest.raises(runs.RunError, match="lacks part of its summary"):
        aerscreen._check_output(tmp_path)


def test_bpip_output_has_every_stack(tmp_path):
    for name in ("bpip.out", "bpip.sum"):
        shutil.copyfile(config.MODELS / "bpip" / name, tmp_path / name)
    (tmp_path / "run.log").write_text("")
    assert bpip._check_output(tmp_path)["stacks"] == len(bpip.stacks())
    last = bpip.stacks()[-1]["id"]
    lines = (tmp_path / "bpip.out").read_text().splitlines()
    (tmp_path / "bpip.out").write_text("\n".join(line for line in lines if last not in line.split()))
    with pytest.raises(runs.RunError, match="holds the stacks"):
        bpip._check_output(tmp_path)


def test_short_meteorology_without_a_record_is_not_passed_on(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "WORK", tmp_path / "_work")
    source = met.work_dir("t")
    source.mkdir(parents=True)
    write_met(source)
    aermod.stage_met(tmp_path, "t")
    assert (tmp_path / "t.sfc").read_bytes() == (source / "t.sfc").read_bytes()
    write_met(source, drop=("sfc", 100))
    with pytest.raises(runs.RunError, match=r"t\.sfc holds"):
        aermod.stage_met(tmp_path, "t")


@pytest.mark.parametrize(
    "reader",
    [checks.meteorology, plots.wind_rose, lambda: post.Clock(np.arange(31010101, 31010125))],
    ids=["checks", "wind rose", "clock"],
)
def test_surface_file_of_a_damaged_run_is_not_read(reader, monkeypatch):
    def damaged(tag):
        raise runs.RunError("the run is not whole")

    monkeypatch.setattr(met, "finished_dir", damaged)
    monkeypatch.setattr(met, "read_sfc", lambda path: pytest.fail("the surface file was read"))
    with pytest.raises(runs.RunError, match="not whole"):
        reader()


# ---------------------------------------------------- each wrapper, start to end


@pytest.fixture
def played(tmp_path, monkeypatch):
    """Every program copies the files of ``output`` into its run folder and ends with ``exit_code``."""
    for name in ("WORK", "TOOLS", "RAW"):
        monkeypatch.setattr(config, name, tmp_path / name.lower())
    kept = config.MODELS
    monkeypatch.setattr(config, "MODELS", tmp_path / "models")
    monkeypatch.setitem(config.load("runs")["placement"], "wait_s", 0.01)
    start = subprocess.Popen
    script = (
        "import os, shutil, sys; shutil.copytree(sys.argv[1], '.', dirs_exist_ok=True); "
        "print(sys.argv[3], flush=True); code = int(sys.argv[2]); "
        "os.kill(os.getpid(), 9) if code < 0 and os.name == 'posix' else os._exit(code)"
    )

    class Played:
        output = tmp_path / "output"
        exit_code = 0
        screen = ""
        starts = 0
        models = kept

        def tool(self, *parts):
            path = config.TOOLS.joinpath(*parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"program")

    made = Played()
    made.output.mkdir()

    def popen(command, **options):
        if not str(command[0]).endswith(".exe"):
            return start(command, **options)
        made.starts += 1
        made.command, made.options = [str(word) for word in command], options
        return start(
            [sys.executable, "-I", "-S", "-c", script, str(made.output), str(made.exit_code), made.screen], **options
        )

    monkeypatch.setattr(runs.subprocess, "Popen", popen)
    return made


def play_bpip(played, monkeypatch):
    played.tool("bpip", "Bpipprm.exe")
    for name in ("bpip.out", "bpip.sum"):
        shutil.copyfile(played.models / "bpip" / name, played.output / name)
    return "bpip", lambda: bpip.run("case")


def play_aerscreen(played, monkeypatch):
    for parts in [("aerscreen", "AERSCREEN.exe"), ("aerscreen", "MAKEMET.exe"), ("aermod", "aermod.exe")]:
        played.tool(*parts)
    played.tool("bpip", "Bpipprm.exe")
    kept = next((played.models / "aerscreen").iterdir())
    for name in ("AERSCREEN.OUT", "aerscreen.inp"):
        shutil.copyfile(kept / name, played.output / name)
    (played.output / "aerscreen.log").write_text(" AERSCREEN Finished Successfully\n")
    monkeypatch.setattr(aerscreen, "answers", lambda *given: "answers\n")
    return "aerscreen", lambda: aerscreen.run_case("case", "title", 1.0, {}, [0.0, 0.0])


def play_aermet(played, monkeypatch):
    played.tool("aermet", "aermet.exe")
    write_met(played.output, tag="case")
    (played.output / "run.log").unlink()
    for name in ("prepare_surface", "prepare_upper_air"):
        monkeypatch.setattr(met, name, lambda path, *given: path.write_text("records") and 1)
    return "aermet", lambda: met.run("case")


def play_calpuff(played, monkeypatch):
    played.tool("calpuff", "CALPUFF", "calpuff.exe")
    demo = config.TOOLS / "calpuff" / "CALPUFF" / "DEMO"
    demo.mkdir(exist_ok=True)
    (demo / "CPUF.INP").write_text("template")
    calpuff_folder(played.output, 4, "")
    (played.output / "run.log").unlink()
    monkeypatch.setattr(sensitivity, "sources", list)
    monkeypatch.setattr(sensitivity, "near_receptors", lambda: RECEPTORS[:2])
    monkeypatch.setattr(calpuff, "emission_rates", lambda sources: {})
    monkeypatch.setattr(calpuff, "prepare_met", lambda work, hours: {"missing": [False] * 4, "temperature_filled": 0})
    monkeypatch.setattr(calpuff, "control_file", lambda *given: ("control file", [{"setting": "a", "value": 1}]))
    monkeypatch.setitem(config.load("calpuff")["runs"], "start_delay_s", 0)
    return "calpuff", lambda: calpuff.run("case", 1, slice(0, 4), (2031, 1, 1), {})


PLAYS = [play_bpip, play_aerscreen, play_aermet, play_calpuff]


@pytest.mark.parametrize("play", PLAYS)
def test_each_wrapper_records_its_run_and_uses_it_again(played, monkeypatch, play):
    model, run = play(played, monkeypatch)
    first = run()
    folder = config.WORK / model / "case"
    assert finished(folder)
    before = contents(folder)
    again = run()
    assert played.starts == 1
    assert contents(folder) == before
    np.testing.assert_equal(again, first)


def test_aerscreen_is_given_its_answers_and_its_folder(played, monkeypatch):
    _, run = play_aerscreen(played, monkeypatch)
    run()
    folder = config.WORK / "aerscreen" / "case"
    assert played.command == [str(folder) + ".staging" + os.sep + "aerscreen.exe"]
    assert Path(played.options["stdin"].name).name == "answers.txt"
    assert played.options["env"]["PATH"].split(os.pathsep)[0] == str(folder) + ".staging"


@pytest.mark.parametrize(
    ("play", "listing"), [(play_aerscreen, "aerscreen.log"), (play_aermet, "case.rpt"), (play_calpuff, "CPUF.LST")]
)
def test_whole_output_without_the_success_message_is_refused(played, monkeypatch, play, listing):
    model, run = play(played, monkeypatch)
    (played.output / listing).write_text("no message")
    with pytest.raises(runs.RunError, match="did not report"):
        run()
    assert not (config.WORK / model / "case").exists()


def test_calpuff_run_follows_the_temperatures_filled(played, monkeypatch):
    _, run = play_calpuff(played, monkeypatch)
    run()
    monkeypatch.setattr(calpuff, "prepare_met", lambda work, hours: {"missing": [False] * 4, "temperature_filled": 2})
    run()
    assert played.starts == 2
    assert "2 temperatures filled" in (config.WORK / "calpuff" / "case" / "status.txt").read_text()


@pytest.mark.parametrize("exit_code", [-1, 0, 1])  # -1 is a crash on either system
def test_calpuff_stop_is_accepted_whatever_its_exit_code(played, monkeypatch, exit_code):
    play_calpuff(played, monkeypatch)
    calpuff_folder(played.output, 3, "", listing="")
    (played.output / "run.log").unlink()
    played.screen, played.exit_code = STOP, exit_code
    given = (slice(0, 4), (2031, 1, 1), {})
    assert np.isnan(calpuff.run("case", calpuff.MBDW["prime"], *given)[:, 0]).tolist() == [False, False, False, True]
    assert json.loads((config.WORK / "calpuff" / "case" / runs.RECORD).read_text())["facts"]["outcome"] == "stopped"
    played.exit_code = -1
    with pytest.raises(runs.RunError, match="crashed"):
        calpuff.run("isc", calpuff.MBDW["isc"], *given)
    play_calpuff(played, monkeypatch)
    played.screen = ""
    with pytest.raises(runs.RunError, match=r"wrote every hour .* and crashed"):
        calpuff.run("whole", calpuff.MBDW["prime"], *given)


@pytest.mark.parametrize("play", PLAYS)
def test_each_wrapper_refuses_a_program_that_wrote_nothing(played, monkeypatch, play):
    model, run = play(played, monkeypatch)
    played.output = played.output.with_name("empty")
    played.output.mkdir()
    with pytest.raises((RuntimeError, OSError)):
        run()
    assert not (config.WORK / model / "case").exists()
    assert (config.WORK / model / "case.failed").exists()


@pytest.mark.parametrize("play", [play_bpip, play_aerscreen])
def test_exit_code_of_a_failed_program_counts_although_its_output_is_whole(played, monkeypatch, play):
    model, run = play(played, monkeypatch)
    played.exit_code = 3
    with pytest.raises(runs.RunError, match="exit code 3"):
        run()
    assert not (config.WORK / model / "case").exists()


# ---------------------------------------------------------------------- downloads


def test_member_left_by_an_interrupted_extraction_is_replaced(tmp_path):
    with zipfile.ZipFile(tmp_path / "a.zip", "w") as bundle:
        bundle.writestr("sub/model.exe", b"program")
    target = tmp_path / "tools" / "sub" / "model.exe"
    with zipfile.ZipFile(tmp_path / "a.zip") as bundle:
        for left in (None, b"prog", b"PROGRAM"):
            if left is not None:
                target.write_bytes(left)
            fetch.unpack(bundle, "sub/model.exe", tmp_path / "tools")
            assert target.read_bytes() == b"program"
        kept = [target.with_name(name).read_bytes() for name in ("model.exe.replaced", "model.exe.replaced_2")]
        assert kept == [b"prog", b"PROGRAM"]
        os.utime(target, (1, 1))
        fetch.unpack(bundle, "sub/model.exe", tmp_path / "tools")
    assert target.stat().st_mtime == 1


def test_short_download_is_not_kept(tmp_path, monkeypatch):
    source = tmp_path / "source.txt"
    source.write_bytes(b"twelve bytes")
    url = source.as_uri()
    assert fetch.download(url, tmp_path / "whole.txt")
    opened = fetch.urllib.request.urlopen

    def longer(request, timeout):
        response = opened(request, timeout=timeout)
        response.headers.replace_header("Content-Length", "20")
        return response

    monkeypatch.setattr(fetch.urllib.request, "urlopen", longer)
    with pytest.raises(OSError, match="ended after 12 of 20 bytes"):
        fetch.download(url, tmp_path / "short.txt")
    assert not (tmp_path / "short.txt").exists()


# ------------------------------------------------------- files that may not be lost or mixed


@pytest.mark.parametrize("name", ["aermod.inp", "summary.txt"])
def test_file_edited_by_hand_is_not_deleted(case, name):
    case.run()
    (case.work / name).write_text("mine")
    case.run()
    assert finished(case.work)
    assert (config.WORK / "unrecorded" / "aermod" / "case" / name).read_text() == "mine"


def test_record_that_lists_a_file_without_its_hash_does_not_free_it(case):
    case.work.mkdir(parents=True)
    (case.work / "notes.txt").write_text("mine")
    (case.work / runs.RECORD).write_text(json.dumps({"files": {"notes.txt": 1}}))
    runs.discard(case.work)
    assert (config.WORK / "unrecorded" / "aermod" / "case" / "notes.txt").read_text() == "mine"


def test_weather_files_of_two_runs_are_not_mixed(case, monkeypatch):
    """AERMET's folder is replaced between the copy of the surface file and that of the profile file."""
    copyfile = shutil.copyfile

    def replaced(source, target):
        copyfile(source, target)
        if Path(source).suffix == ".sfc":
            case.met(HOURS, wind=3.0)

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "copyfile", replaced)
        with pytest.raises(runs.RunError, match="was replaced while its files were copied"):
            case.run()
    assert case.starts == 0
    case.run()
    assert case.starts == 1


def test_weather_files_of_another_run_are_refused(case):
    case.run()
    assert aermod.met_used("case", "syn") == case.work
    with pytest.raises(runs.RunError, match="was not made with the weather files other"):
        aermod.met_used("case", "other")


def test_bpip_run_with_a_failure_mark_is_not_used_again(played, monkeypatch):
    _, run = play_bpip(played, monkeypatch)
    played.screen = "bad table"
    run()
    run()
    assert played.starts == 1
    marks = config.load("runs")["failure"]
    monkeypatch.setitem(marks, "marks", [*marks["marks"], "bad table"])
    with pytest.raises(runs.RunError, match='reported "bad table"'):
        run()
    assert played.starts == 2


def test_calpuff_takes_the_weather_files_of_the_aermod_run(monkeypatch, tmp_path):
    def other_weather(tag, met_tag):
        raise runs.RunError(f"{tag} was made with other files than {met_tag}")

    monkeypatch.setattr(aermod, "load_unit", lambda tag: {"flags": np.zeros((2, 1), dtype=bool)})
    monkeypatch.setattr(aermod, "met_used", other_weather)
    with pytest.raises(runs.RunError, match="unit was made with other files than"):
        calpuff.prepare_met(tmp_path, slice(0, 1))
