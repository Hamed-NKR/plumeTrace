import importlib
import re
import subprocess
import sys

import pytest

from plumetrace import __main__ as cli
from plumetrace import config, reference
from plumetrace.runs import RunError


@pytest.fixture
def calls(monkeypatch):
    """Replace every step with a recorder, so no step does real work."""
    seen = []

    def fake_run(step, args):
        seen.append((step, list(args)))

    monkeypatch.setattr(cli, "run", fake_run)
    return seen


def test_no_step_prints_usage(capsys):
    assert cli.main(["plumetrace"]) == 2
    printed = capsys.readouterr()
    assert "no step was given" in printed.err
    assert "usage" in printed.out


def test_usage_lists_every_step_and_option(capsys):
    cli.usage()
    lines = capsys.readouterr().out.splitlines()
    for step, (_, _, text) in cli.STEPS.items():
        assert any(line.split() == [step, *text.split()] for line in lines)
    described = {line.split()[0]: line for line in lines if line.startswith("  --")}
    assert described.keys() == set().union(*cli.OPTIONS.values())
    assert "(check-runs, all)" in described["--rerun"]
    assert all("(record)" in described[option] for option in cli.OPTIONS["record"])


@pytest.mark.parametrize("step", ["inventroy", "check", "--rerun"])
def test_unknown_step_is_refused(calls, capsys, step):
    assert cli.main(["plumetrace", step]) == 2
    assert calls == []
    printed = capsys.readouterr()
    assert f"there is no step {step}\n" in printed.err
    assert "usage" in printed.out


@pytest.mark.parametrize("step", ["check-runs", "check-report", "validate", "all"])
def test_mistyped_option_is_refused(calls, capsys, step):
    # A mistyped option must stop before any step runs.
    assert cli.main(["plumetrace", step, "--rerunn"]) == 2
    assert calls == []
    assert f"{step} does not take --rerunn" in capsys.readouterr().err


@pytest.mark.parametrize("step", sorted(set(cli.STEPS) - {"check-runs"}))
def test_option_of_another_step_is_refused(calls, step):
    assert cli.main(["plumetrace", step, "--rerun"]) == 2
    assert calls == []


@pytest.mark.parametrize("args", [["check-runs"], ["check-runs", "--rerun"], ["check-report"], ["validate"]])
def test_check_steps_are_accepted(calls, args):
    assert cli.main(["plumetrace", *args]) == 0
    assert calls == [(args[0], args[1:])]


@pytest.mark.parametrize("args", [["--reason"], ["--reasons=text"], ["reason=text"], ["--rerun=yes"], ["--confirm"]])
def test_option_with_a_value_needs_its_exact_form(calls, capsys, args):
    assert cli.main(["plumetrace", "record", *args]) == 2
    assert calls == []
    assert f"record does not take {args[0]}" in capsys.readouterr().err


def test_record_receives_its_options_by_name(monkeypatch):
    received = []
    monkeypatch.setattr(reference, "record", lambda **options: received.append(options) or [])
    assert cli.main(["plumetrace", "record"]) == 0
    assert cli.main(["plumetrace", "record", "--reason=stack = 8 m, new", "--confirm=ab12"]) == 0
    assert received == [{"reason": "", "confirm": ""}, {"reason": "stack = 8 m, new", "confirm": "ab12"}]


def test_failed_model_run_ends_with_its_message(monkeypatch, capsys):
    def fail(step, args):
        raise RunError("AERMOD processed 47 hours, not 48")

    monkeypatch.setattr(cli, "run", fail)
    assert cli.main(["plumetrace", "all"]) == 1
    assert capsys.readouterr().err == f"error: {cli.ALL[0]}: AERMOD processed 47 hours, not 48\n"


def test_all_runs_its_steps_in_order(calls):
    assert cli.main(["plumetrace", "all", "--rerun"]) == 0
    assert [step for step, _ in calls] == cli.ALL
    # The report compares with the direct runs, so they come first.
    assert cli.ALL[-2:] == ["check-runs", "check-report"]


def test_each_check_step_calls_its_own_function(monkeypatch):
    received = []

    class FakeChecks:
        @staticmethod
        def build_runs(rerun=False):
            received.append(("check-runs", rerun))

        @staticmethod
        def build_report():
            received.append("check-report")

        @staticmethod
        def validate():
            received.append("validate")

    monkeypatch.setattr(importlib, "import_module", lambda name: FakeChecks)
    cli.run("check-runs", ["--rerun"])
    cli.run("check-runs", [])
    cli.run("check-report", ["--rerun"])  # as "all --rerun" calls it
    assert cli.main(["plumetrace", "validate"]) == 0
    assert received == [("check-runs", True), ("check-runs", False), "check-report", "validate"]


@pytest.mark.parametrize("step", sorted(cli.STEPS))
def test_every_step_names_a_function(step):
    module, function, _ = cli.STEPS[step]
    assert callable(getattr(importlib.import_module(f"plumetrace.{module}"), function))


def test_exit_status_reaches_the_shell():
    done = subprocess.run(
        [sys.executable, "-m", "plumetrace", "check-runs", "--rerunn"], cwd=config.ROOT, capture_output=True, text=True
    )
    assert done.returncode == 2
    assert "error: check-runs does not take --rerunn" in done.stderr


def test_messages_of_the_modules_reach_the_console_in_order():
    # A fresh process, because pytest installs log handlers of its own.
    code = """
import logging, sys
from plumetrace import __main__ as cli, report

def build():
    print("printed")
    logging.getLogger("plumetrace.aermod").info("logged")
    logging.getLogger("plumetrace.aermod").debug("hidden")
    for name in ["matplotlib", "plumetrace_other", "plumetrace.met"]:
        logging.getLogger(name).setLevel(logging.DEBUG)
        logging.getLogger(name).debug("hidden")
    logging.getLogger("matplotlib").info("hidden")
    logging.getLogger("plumetrace_other").info("hidden")
    print("printed again")

report.build = build
sys.exit(cli.main(["plumetrace", "tables"]))
"""
    done = subprocess.run([sys.executable, "-c", code], cwd=config.ROOT, capture_output=True, text=True)
    assert (done.returncode, done.stderr) == (0, "")
    assert done.stdout.splitlines() == ["--- tables", "printed", "logged", "printed again"]


def test_getting_started_lists_every_step_with_its_module():
    page = (config.ROOT / "docs" / "getting_started.md").read_text(encoding="utf-8")
    listed = dict(re.findall(r"^\| `([\w-]+)` \| `(\w+)` \|", page, re.MULTILINE))
    assert listed == {step: module for step, (module, _, _) in cli.STEPS.items()}


def test_commands_in_the_pages_exist():
    pages = [config.ROOT / "README.md", *(config.ROOT / "docs").glob("*.md")]
    text = "\n".join(page.read_text(encoding="utf-8") for page in pages)
    named = set(re.findall(r"-m plumetrace ([\w-]+)", text))
    assert {"validate", "check-runs", "check-report"} <= named <= {*cli.STEPS, "all"}
