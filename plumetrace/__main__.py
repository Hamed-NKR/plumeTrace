"""Command line entry: ``python -m plumetrace <step>``.

The steps are listed in the order they depend on each other. ``all`` runs
them from the inventory to the check report, except ``fetch``, ``workbook`` (it
needs Excel), ``calpuff`` (its program is obtained separately), ``validate``,
which checks existing output and rebuilds nothing, and ``compare`` and
``record``, which work with the reference values. Each step is the named
function of one module, imported only when the step runs. The configuration of
the case is checked first, so that no step starts with a wrong value.
``--case=<name>`` takes the case in ``cases/<name>/`` in place of the one at
the root.
"""

from __future__ import annotations

import importlib
import logging
import sys

from . import config, schema
from .runs import RunError

# step name: (module in the package, function to call, one-line description for the usage text)
STEPS = {
    "fetch": ("fetch", "build", "download the public data and the model programs"),
    "inventory": ("inventory", "build", "emission rates, release parameters and annual totals"),
    "workbook": ("workbook", "build", "the inventory workbook, saved by Excel and compared with the script"),
    "landcover": ("landcover", "build", "surface characteristics from the federal land cover raster"),
    "met": ("met", "build_all", "AERMET processing and its completeness tables"),
    "bpip": ("bpip", "build", "building downwash inputs from BPIPPRM"),
    "aerscreen": ("aerscreen", "build", "screening of one generator at each data-sheet load"),
    "aermod": ("aermod", "build", "unit-rate AERMOD run with hourly output at every receptor"),
    "baseline": ("background", "build", "baseline statistics from the BC air data archive"),
    "results": ("post", "build", "scenario statistics, result tables and receptor fields"),
    "sensitivity": ("sensitivity", "build", "sensitivity runs"),
    "calpuff": ("calpuff", "build", "a light CALPUFF run beside AERMOD (the program is obtained separately)"),
    "figures": ("plots", "build", "every figure, drawn from the result tables"),
    "tables": ("report", "build", "the result tables inside the README and the method notes"),
    "check-runs": ("checks", "build_runs", "the direct AERMOD runs that the checks compare with"),
    "check-report": ("checks", "build_report", "every check, the saved check results, and the page tables rebuilt from them"),
    "validate": ("checks", "validate", "every check on the existing output, without a model run or a change to the output"),
    "compare": ("reference", "print_differences", "the results, figures and model files against the recorded reference values"),
    "record": ("reference", "accept", "the present output as the new reference values"),
}
# Steps run by "all", in order.
ALL = ["inventory", "landcover", "met", "bpip", "aerscreen", "aermod", "baseline", "results", "sensitivity", "figures",
       "tables", "check-runs", "check-report"]
# Options a step accepts. "all" accepts the options of the steps it runs. A name that ends with = takes a value.
EVERY_STEP = {"--case="}  # accepted by every step
OPTIONS = {"check-runs": {"--rerun"}, "record": {"--reason=", "--confirm="}}


def run(step: str, args: list[str]) -> None:
    """Run one step. ``--rerun`` tells it to repeat runs whose output is there, and ``--name=value`` is passed on by name."""
    module, function, _ = STEPS[step]
    target = getattr(importlib.import_module(f"plumetrace.{module}"), function)
    options = OPTIONS.get(step, set())
    if "--rerun" in options:
        target(rerun="--rerun" in args)
    else:
        given = [arg.partition("=") for arg in args if option_name(arg) in options]
        target(**{name.removeprefix("--"): value for name, _, value in given})


def option_name(arg: str) -> str:
    """An option as it stands in ``OPTIONS``, so ``--reason=text`` is ``--reason=``."""
    name, equals, _ = arg.partition("=")
    return name + equals


def usage() -> None:
    """Print the steps and their options."""
    print("usage: python -m plumetrace <step> [options]\n")
    for name, (_, _, text) in STEPS.items():
        print(f"  {name:<13} {text}")
    print(f"  {'all':<13} " + ", ".join(ALL))
    print("\noptions:\n  --case=       (every step) the folder in cases/ that holds the case, in place of the case at the root")
    print("  --rerun       (check-runs, all) repeat the direct AERMOD runs of the checks")
    print("  --reason=     (record) why the reference values change")
    print("  --confirm=    (record) the code that record prints with the differences")


def start_logging() -> None:
    """Show the package's own messages from INFO up among the printed output, and those of other packages from WARNING up."""
    console = logging.StreamHandler(sys.stdout)
    console.addFilter(lambda entry: entry.levelno >= (logging.INFO if entry.name.split(".")[0] == "plumetrace" else logging.WARNING))
    logging.basicConfig(format="%(message)s", handlers=[console])
    logging.getLogger("plumetrace").setLevel(logging.INFO)


def refuse(message: str) -> int:
    """Print what is wrong with the command line, then the usage. Returns the exit status of a usage error."""
    print(f"error: {message}\n", file=sys.stderr)
    usage()
    return 2


def main(argv: list[str]) -> int:
    """Check the configuration and run the step named on the command line, or every step of ``all``. Returns the exit status."""
    if len(argv) < 2:
        return refuse("no step was given")
    if argv[1] not in STEPS and argv[1] != "all":
        return refuse(f"there is no step {argv[1]}")
    steps = ALL if argv[1] == "all" else [argv[1]]
    allowed = set().union(EVERY_STEP, *(OPTIONS.get(step, set()) for step in steps))
    unknown = [arg for arg in argv[2:] if option_name(arg) not in allowed]
    if unknown:
        # A mistyped option must not fall back silently to the default, such as reusing old check runs.
        return refuse(f"{argv[1]} does not take {' '.join(unknown)}")
    cases = [arg.partition("=")[2] for arg in argv[2:] if option_name(arg) in EVERY_STEP]
    if len(cases) > 1 or "" in cases:
        return refuse("--case takes the name of one case")
    if cases or config.further():
        try:
            config.select(*cases)
        except config.DataError as error:
            return refuse(str(error))
    try:
        schema.validate()
    except schema.ConfigError as problems:
        print(f"error: the configuration has to be corrected before a step can run\n\n{problems}", file=sys.stderr)
        return 2
    start_logging()
    for step in steps:
        print(f"--- {step}")
        try:
            run(step, argv[2:])
        except (RunError, schema.ConfigError, config.DataError) as error:
            print(f"error: {step}: {error}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
