import importlib
import re
import shutil
import subprocess
import sys

import pytest

from plumetrace import __main__ as cli
from plumetrace import checks, config, inventory, landcover, reference, schema, sensitivity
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


@pytest.fixture
def broken_config(monkeypatch, tmp_path):
    """A copy of the configuration in which a key is missing that the modules read when they are imported."""
    folder = tmp_path / "config"
    shutil.copytree(config.CONFIG_DIR, folder)
    text = (folder / "site.toml").read_text(encoding="utf-8")
    without, removed = re.subn(r"(\n\[meteorology\]\n)years = .*\n", r"\1", text)
    assert removed == 1
    (folder / "site.toml").write_text(without, encoding="utf-8")
    monkeypatch.setattr(config, "CONFIG_DIR", folder)
    return folder


CONFIG_MESSAGE = """error: the configuration has to be corrected before a step can run

site.toml: meteorology.years is required and is missing.
"""


@pytest.mark.parametrize("step", [*sorted(cli.STEPS), "all"])
def test_no_step_runs_with_a_wrong_configuration(calls, capsys, broken_config, step):
    assert cli.main(["plumetrace", step]) == 2
    assert calls == []
    printed = capsys.readouterr()
    assert (printed.out, printed.err) == ("", CONFIG_MESSAGE)


def test_a_wrong_command_line_is_reported_before_the_configuration(calls, capsys, broken_config):
    assert cli.main(["plumetrace", "tables", "--rerun"]) == 2
    assert calls == []
    printed = capsys.readouterr()
    assert "tables does not take --rerun" in printed.err
    assert "site.toml" not in printed.err


def test_the_configuration_is_checked_once_and_before_the_first_step(monkeypatch):
    order = []
    monkeypatch.setattr(schema, "validate", lambda: order.append("schema"))
    monkeypatch.setattr(cli, "run", lambda step, args: order.append(step))
    assert cli.main(["plumetrace", "all"]) == 0
    assert order == ["schema", *cli.ALL]


@pytest.mark.parametrize("step", ["aermod", "compare"])
def test_a_wrong_configuration_ends_a_fresh_process_without_a_traceback(broken_config, step):
    # A fresh process, because a module that is already imported does not read the configuration again.
    code = f"""
import sys
from pathlib import Path
from plumetrace import config
config.CONFIG_DIR = Path({str(broken_config)!r})
from plumetrace import __main__ as cli
sys.exit(cli.main(["plumetrace", {step!r}]))
"""
    done = subprocess.run([sys.executable, "-c", code], cwd=config.ROOT, capture_output=True, text=True)
    assert (done.returncode, done.stdout, done.stderr) == (2, "", CONFIG_MESSAGE)


def test_load_without_a_register_row_is_named_without_a_traceback(monkeypatch, capsys):
    monkeypatch.setattr(inventory, "build", lambda: inventory.generator_case(80))
    assert cli.main(["plumetrace", "inventory"]) == 1
    source = inventory.GEN_SOURCE
    assert capsys.readouterr().err == (
        f"error: inventory: inventory/evidence_register.csv has no row for source {source!r}, parameter 'brake_power' "
        "and load 80, which the configuration asks for\n"
    )


def test_check_with_a_source_that_the_register_lacks_is_named_without_a_traceback(monkeypatch, capsys):
    monkeypatch.setattr(checks, "validate", checks.hand_calculations)
    monkeypatch.setattr(inventory, "GEN_SOURCE", "GEN1")
    monkeypatch.setitem(config.load("inventory")["register"], "generator_source", "GEN1")
    assert cli.main(["plumetrace", "validate"]) == 1
    assert "has no row for source 'GEN1', parameter 'brake_power' and load 100" in capsys.readouterr().err


@pytest.mark.parametrize(("parameter", "source"), [("SO2_sheet", "GEN"), ("brake_power", "GEN"), ("NOx", "BOIL")])
def test_hand_calculation_without_its_register_row_is_named(monkeypatch, parameter, source):
    """The rows that the inventory reads as well are taken away after it has read them."""
    rows = inventory.register()
    full, boiler, comparison = inventory.generator_case(100), inventory.boiler_case(), inventory.evidence_comparison()
    monkeypatch.setattr(inventory, "generator_case", lambda load: full)
    monkeypatch.setattr(inventory, "boiler_case", lambda: boiler)
    monkeypatch.setattr(
        inventory, "register", lambda: {key: row for key, row in rows.items() if key != (source, parameter, "100")}
    )
    monkeypatch.setattr(inventory, "evidence_comparison", lambda: comparison)
    with pytest.raises(schema.ConfigError, match=f"no row for source '{source}', parameter '{parameter}' and load 100"):
        checks.hand_calculations()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"unit": "g/kWh"}, "in 'g/kWh', and the inventory converts it from 'g/bhp-h'"),
        ({"value": "n/a"}, "gives 'n/a' for source 'GEN', parameter 'SO2_sheet' and load 100, which is not a number"),
        ({"value": "nan"}, "gives 'nan' for source 'GEN'"),
    ],
)
def test_hand_calculation_with_a_wrong_register_row_is_named(monkeypatch, change, message):
    """SO2_sheet is read by the checks only."""
    rows = inventory.register()
    key = ("GEN", "SO2_sheet", "100")
    monkeypatch.setattr(inventory, "register", lambda: rows | {key: rows[key] | change})
    with pytest.raises(schema.ConfigError, match=re.escape(message)):
        checks.hand_calculations()


def test_repeated_case_name_stops_the_sensitivity_step_before_a_run(monkeypatch, capsys):
    """The roughness length of the site is known in the run only, so the step looks at the names itself."""
    cases = {case: dict(entry) for case, entry in sensitivity.CASES.items()}
    cases["no_building"]["name"] = "roughness 0.31 m"
    monkeypatch.setattr(sensitivity, "CASES", cases)
    monkeypatch.setattr(landcover, "setting", lambda latitude, longitude: {"z0_1km": {"summer": 0.31}})
    monkeypatch.setattr(sensitivity, "model_run", lambda *args, **options: pytest.fail("a model was started"))
    assert cli.main(["plumetrace", "sensitivity"]) == 1
    assert capsys.readouterr().err == (
        "error: sensitivity: sensitivity.toml: cases.roughness_site.name must differ from cases.no_building.name, "
        "and both give 'roughness 0.31 m'.\n"
    )


def test_repeated_name_with_the_base_load_is_refused_by_validate(tmp_path, monkeypatch, capsys):
    folder = tmp_path / "config"
    shutil.copytree(config.CONFIG_DIR, folder)
    path = folder / "sensitivity.toml"
    text = path.read_text(encoding="utf-8")
    for case, name in (("test_load", "{base_load}"), ("no_building", "full load")):
        text, count = re.subn(rf'(\[cases\.{case}\]\nname = )"[^"]*"', rf'\g<1>"{name}"', text)
        assert count == 1, case
    path.write_text(text, encoding="utf-8")
    monkeypatch.setattr(config, "CONFIG_DIR", folder)
    monkeypatch.setattr(cli, "run", lambda *args: pytest.fail("a step was started"))
    assert cli.main(["plumetrace", "validate"]) == 2
    assert (
        "cases.test_load.name must differ from cases.no_building.name, and both give 'full load'"
        in capsys.readouterr().err
    )


def test_texts_of_the_sensitivity_cases_match_the_saved_table():
    saved = config.read_csv(config.ROOT / "results" / "sensitivity.csv")
    z0 = float(next(row["case"] for row in reversed(saved[:-1]) if row["case"].startswith("roughness")).split()[1])
    assert list(sensitivity.case_texts(z0).values()) == [(row["case"], row["what_changes"]) for row in saved]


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
