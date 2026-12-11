"""Command line entry: ``python -m plumetrace <step>``.

The steps are listed in the order they depend on each other. ``all`` runs
them from the inventory to the checks, except ``fetch``, ``workbook`` (it needs
Excel) and ``calpuff`` (its program is obtained separately). Each step is the
named function of one module, imported only when the step runs.
"""

from __future__ import annotations

import importlib
import sys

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
    "check": ("checks", "build", "worked cases, hand calculations and direct model runs"),
}
# Steps run by "all", in order.
ALL = ["inventory", "landcover", "met", "bpip", "aerscreen", "aermod", "baseline", "results", "sensitivity", "figures",
       "tables", "check"]
# Options a step accepts. "all" accepts the options of the steps it runs.
OPTIONS = {"check": {"--rerun"}}


def run(step: str, args: list[str]) -> None:
    """Run one step. The check step takes ``--rerun`` to repeat its direct model runs."""
    module, function, _ = STEPS[step]
    target = getattr(importlib.import_module(f"plumetrace.{module}"), function)
    if step == "check":
        target(rerun="--rerun" in args)
    else:
        target()


def usage() -> None:
    """Print the steps and their options."""
    print("usage: python -m plumetrace <step> [options]\n")
    for name, (_, _, text) in STEPS.items():
        print(f"  {name:<12} {text}")
    print(f"  {'all':<12} " + ", ".join(ALL))
    print("\noptions:\n  --rerun      (check, all) repeat the direct AERMOD runs of the checks")


def main(argv: list[str]) -> int:
    """Run the step named on the command line, or every step of ``all``. Returns the exit status."""
    if len(argv) < 2 or (argv[1] not in STEPS and argv[1] != "all"):
        usage()
        return 2                                        # usage error
    steps = ALL if argv[1] == "all" else [argv[1]]
    allowed = set().union(*(OPTIONS.get(step, set()) for step in steps))
    unknown = [arg for arg in argv[2:] if arg not in allowed]
    if unknown:
        # A mistyped option must not fall back silently to the default, such as reusing old check runs.
        print(f"error: {argv[1]} does not take {' '.join(unknown)}\n", file=sys.stderr)
        usage()
        return 2
    for step in steps:
        print(f"--- {step}")
        run(step, argv[2:])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
