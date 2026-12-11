import importlib

import pytest

from plumetrace import __main__ as cli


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
    assert "usage" in capsys.readouterr().out


def test_unknown_step_is_refused(calls):
    assert cli.main(["plumetrace", "inventroy"]) == 2
    assert calls == []


def test_mistyped_option_is_refused(calls, capsys):
    # Before the fix, "--rerunn" ran the check and quietly reused the old model runs.
    assert cli.main(["plumetrace", "check", "--rerunn"]) == 2
    assert calls == []
    assert "--rerunn" in capsys.readouterr().err


def test_option_of_another_step_is_refused(calls):
    assert cli.main(["plumetrace", "inventory", "--rerun"]) == 2
    assert calls == []


def test_check_accepts_rerun(calls):
    assert cli.main(["plumetrace", "check", "--rerun"]) == 0
    assert calls == [("check", ["--rerun"])]


def test_all_runs_its_steps_in_order(calls):
    assert cli.main(["plumetrace", "all", "--rerun"]) == 0
    assert [step for step, _ in calls] == cli.ALL


def test_rerun_reaches_the_check_function(monkeypatch):
    received = {}

    def build(rerun=False):
        received["rerun"] = rerun

    class FakeChecks:
        pass

    FakeChecks.build = staticmethod(build)
    monkeypatch.setattr(importlib, "import_module", lambda name: FakeChecks)
    cli.run("check", ["--rerun"])
    assert received == {"rerun": True}
    cli.run("check", [])
    assert received == {"rerun": False}


@pytest.mark.parametrize("step", sorted(cli.STEPS))
def test_every_step_names_a_function(step):
    module, function, _ = cli.STEPS[step]
    assert callable(getattr(importlib.import_module(f"plumetrace.{module}"), function))
