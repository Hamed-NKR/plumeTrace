"""No case value is written into the package.

Every module of the package is parsed and its literals are read. A number, an
address, a station identifier, a path, a colour, a method name, a scenario name
or a text that repeats a configured one has to come from ``config/`` unless
``hardcoded_allowlist.toml`` lists it with its reason. An entry with
``topic`` is a value of the case, and ``topic`` names the file and the table of
the configuration for its subject. The other entries belong to the code.

Constant expressions are worked out first, so a value split over lines, joined
with ``+``, ``%``, ``format`` or ``join``, or put together from names that are
assigned once in the module is read whole. The scan does not run the code.
These forms it cannot see.

- A value from any other function call, from another module, from a data file or
  from a character-code or decoding call.
- The numbers 0, 1, 2 and -1, except where they are given a name in module and
  class settings, defaults and named arguments. ``axis`` is passed there, as the
  position of an array axis. In text they are passed. True and False are not
  read.
- A number worked out from a name, unless all its parts are such small numbers.
  The name and the other parts are read where they stand.
- A name that is bound more than once in the module, also when that is in two
  functions.
- The width and precision of a format, one or two digits joined to a letter, as
  in "G1", a number written as a word, and a colour given by its name.
- A configured text or a method written with other capitals, a part of a
  configured text, or one that is a single word in small letters and stands
  inside a longer text.
- A station identifier made of letters only, as in "CYVR", and a site, fuel or
  source described in words that are missing from ``SHAPES``.
- A folder path that has no file ending and holds capitals, digits or
  backslashes.
- A folder after a gap in an f-string, as in f"{root}/runs".
- The type annotation of a name.
- A method that is missing from the list of names in ``SHAPES`` and from the
  configuration.

The list belongs to the configuration in the repository. A case with other
texts can change what counts as a configured text, and then the list has to
follow.
"""

import ast
import re
import tomllib
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "plumetrace"
CONFIG_DIR = ROOT / "config"
ALLOWLIST = Path(__file__).with_name("hardcoded_allowlist.toml")

# The worked cases of the checks are fixtures with their own inputs and answers.
EXEMPT = {"checks.py", "checks"}
# In the schema these arguments state what a key may hold, not what it holds.
SCHEMA_LIMITS = {"low", "high", "above", "below", "decimals", "count", "choices"}
SCHEMA_KINDS = {"Number", "Text", "Row", "replace", "_span", "_seasonal"}
SMALL = {0, 1, 2, -1}
CONFIG_FILES = {path.stem for path in CONFIG_DIR.glob("*.toml")}
# Grounds for a literal to stay in the code.
KINDS = {"calendar", "index", "file-format", "unit", "key", "layout"}
# Only the drawing code has a layout.
LAYOUT_FILE = "plots.py"

# A number on its own or with a unit, a decimal number anywhere except in PM2.5, three digits or more after a letter,
# a number before an underscore, two digits or more after one, the two numbers of a size such as 60x40, and the hours
# of a time zone.
NUMBER = re.compile(
    r"(?<![\w.#%])(?<![A-Za-z]-)(\d*\.?\d+(?:[eE][-+]?\d+)?)(?:[A-Za-z%]+\d?)?(?![\w]|\.\d)"
    r"|(?<!PM)(?<![\d.])(\d+\.\d+)(?![\d.])"
    r"|(?<=[A-Za-z_])(?<!sha)(\d{3,})(?!\d)"
    r"|(?<=[A-Za-z]-)(?<!SHA-)(\d{3,})(?!\d)"
    r"|(?<![\w.])(\d+)(?=_|x\d)"
    r"|(?<=\dx)(\d+)"
    r"|(?<=_)(\d{2,})(?!\d|\.\d)"
    r"|(?<=_)(\d+)(?=_)"
    r"|(?<=UTC)([-+]\d+)"
)
SHAPES = {
    "address": re.compile(r"\b(?:https?|ftp|file)://|\bwww\.|\b[\w-]+\.(?:gov|com|org|net|ca|edu)\b", re.IGNORECASE),
    "station": re.compile(r"(?<![\w.#])(?:\d{6}-\d{5}|(?!0+\b)\d{5,}|[A-Z]{2}[A-Z0-9]{4}\d{5}|E\d{6})\b"),
    "path": re.compile(
        r"\b[A-Za-z]:[\\/]|\\\\\w|(?:^|[\s\"'])\.{0,2}/\w|\w/\w[\w/.-]*\.\w|(?-i:^[a-z_-]{3,}(?:/[a-z_-]{3,})+$)|"
        r"\.(?:csv|toml|txt|md|xlsx|png|npy|npz|json|parquet|gz|zip|exe|inp|out|sfc|pfl|dat|lst|con|tif|py|rpt|msg|log|sum|isd|igra|bin)\b",
        re.IGNORECASE,
    ),
    "colour": re.compile(r"#(?:[0-9A-Fa-f]{3,4}|[0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})\b|^[0-9A-F]{6}$"),
    # Options of the models and methods that a case can choose between.
    "method": re.compile(
        r"(?<![A-Za-z0-9])(?:DFAULT|FASTALL|FASTAREA|CONC|OLM|PVMRM|GRSM|TTRM2?|ARM2|NOMINO3|LOWWIND\d?|LOW_WIND|RLINE|FLAT|ELEV|ADJ_U|SUBNWS|REFLEVEL|RANDOM|"
        r"URBANOPT|URBANSRC|ISC|PRIME|AP-42|Method \d+|Tier \d|total conversion|ozone-limiting)(?![A-Za-z0-9])"
    ),
    # Scenarios, fuel and time zone of the first case. They have no entry in the configuration that would give their names.
    "scenario": re.compile(
        r"\b[TE]-(?:bound|sched)\b|\bBoiler alone\b|\bBOILER\b|(?<![A-Za-z0-9])(?:diesel|natural gas)(?![A-Za-z0-9])|\bPacific (?:Standard )?Time\b"
    ),
}


@dataclass(frozen=True)
class Found:
    """One literal, with its place and the reason it was picked up."""

    file: str
    scope: str
    value: str
    line: int
    looks_like: str

    def __str__(self):
        return f"{self.file}:{self.line} in {self.scope}: {self.value!r} ({self.looks_like})"


def names_among(words):
    """A pattern for the configured names. They are texts with a capital, a digit or a space, which prose rarely holds."""
    names = [word for word in words if re.search(r"[A-Z0-9_ ]", word) and re.search(r"[A-Za-z]{2}|[A-Z]\d", word)]
    longest_first = sorted(names, key=len, reverse=True)
    return (
        re.compile(rf"(?<![A-Za-z0-9])(?:{'|'.join(map(re.escape, longest_first))})(?![A-Za-z0-9])") if names else None
    )


def config_words(folder):
    """Every text value of the configuration. No module may repeat one.

    The names of the files and their sections are left out, since the code reads the values by them.
    """
    words, names = set(), {""}

    def collect(item):
        if isinstance(item, str):
            words.add(item)
        elif isinstance(item, (dict, list)):
            for value in item.values() if isinstance(item, dict) else item:
                collect(value)

    for path in sorted(Path(folder).glob("*.toml")):
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        collect(data)
        names |= {path.stem, *data}
    return words - names


# ---------------------------------------------------------------- constant expressions


def single_assignments(tree):
    """The value node of every name that is bound exactly once in the module."""
    values, bound = {}, Counter()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                pairs = [(target, node.value)]
                if isinstance(target, (ast.Tuple, ast.List)) and isinstance(node.value, (ast.Tuple, ast.List)):
                    pairs = list(zip(target.elts, node.value.elts, strict=False))
                values |= {name.id: item for name, item in pairs if isinstance(name, ast.Name)}
        elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and isinstance(node.target, ast.Name):
            values[node.target.id] = node.value
        elif isinstance(node, ast.arg):
            bound[node.arg] += 1
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            bound[node.id] += 1
    return {name: value for name, value in values.items() if value is not None and bound[name] == 1}


OPERATORS = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: f"{a}/{b}" if isinstance(a, str) else a / b,
    ast.FloorDiv: lambda a, b: a // b,
    ast.Mod: lambda a, b: a % b,
    ast.Pow: lambda a, b: a**b if abs(b) <= 20 else None,
    ast.LShift: lambda a, b: a << b if b <= 64 else None,
}


class Folder:
    """Works out constant expressions without running any code."""

    def __init__(self, tree):
        self.names = {}
        assigned = single_assignments(tree)
        grown = True
        while grown:
            grown = False
            for name in assigned.keys() - self.names.keys():
                value = self.fold(assigned[name])
                if value is not None:
                    self.names[name] = value
                    grown = True

    def fold(self, node):
        """The value of a constant expression, or None when it has none."""
        try:
            return self._fold(node)
        except TypeError, ValueError, ArithmeticError, LookupError, AttributeError:
            return None

    def _fold(self, node):
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bytes):
                return node.value.decode("latin-1")
            return (
                node.value if isinstance(node.value, (int, float, str)) and not isinstance(node.value, bool) else None
            )
        if isinstance(node, ast.Name):
            return self.names.get(node.id)
        if isinstance(node, (ast.List, ast.Tuple)):
            items = tuple(self.fold(item) for item in node.elts)
            return None if None in items else items
        if isinstance(node, ast.JoinedStr):
            return self._text(node)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -self.fold(node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in OPERATORS:
            return self._operate(node)
        return self._call(node) if isinstance(node, ast.Call) else None

    def _operate(self, node):
        left, right = self.fold(node.left), self.fold(node.right)
        if left is None or right is None:
            return None
        # A repeated text can grow without limit, so only short ones are worked out.
        sizes = [len(item) if isinstance(item, (str, tuple)) else item for item in (left, right)]
        if (
            isinstance(node.op, ast.Mult)
            and isinstance(left, (str, tuple)) != isinstance(right, (str, tuple))
            and max(sizes) > 1000
        ):
            return None
        result = OPERATORS[type(node.op)](left, right)
        return None if isinstance(result, int) and result.bit_length() > 1000 else result

    def _text(self, node):
        """An f-string, with a gap where a part is known only when the code runs."""
        return "".join(part.value if isinstance(part, ast.Constant) else self._filled(part) for part in node.values)

    def _filled(self, part):
        value = self.fold(part.value)
        if value is None:
            return "{}"
        converted = {ord("s"): str, ord("r"): repr, ord("a"): ascii}.get(part.conversion, lambda same: same)(value)
        return format(converted, self._text(part.format_spec) if part.format_spec else "")

    def _call(self, node):
        arguments = [self.fold(argument) for argument in node.args]
        named = {keyword.arg: self.fold(keyword.value) for keyword in node.keywords}
        if None in arguments or None in named.values() or None in named:
            return None
        if isinstance(node.func, ast.Attribute) and node.func.attr in ("join", "format", "replace"):
            text = self.fold(node.func.value)
            return getattr(text, node.func.attr)(*arguments, **named) if isinstance(text, str) else None
        if isinstance(node.func, ast.Name) and node.func.id in ("str", "int", "float"):
            return {"str": str, "int": int, "float": float}[node.func.id](*arguments)
        return "/".join(arguments) if isinstance(node.func, ast.Name) and node.func.id == "Path" else None


# ---------------------------------------------------------------- reading a module


class Reader(ast.NodeVisitor):
    """Collects the literals of one module that need a reason."""

    def __init__(self, file, tree, words):
        self.file, self.words, self.names = file, words, names_among(words)
        self.scope, self.found = [], []
        self.settings = True  # inside a module or class body, where an assignment is a setting
        self.is_schema = file == "schema.py"
        self.fold = Folder(tree).fold
        self.visit(tree)

    def visit_FunctionDef(self, node):
        for default in [*node.args.defaults, *node.args.kw_defaults]:
            if default is not None:
                self.setting(default)
        self.body(node, settings=False)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node):
        for item in [*node.bases, *node.keywords]:
            self.visit(item)
        self.body(node, settings=True)

    def body(self, node, settings):
        for decorator in node.decorator_list:
            self.visit(decorator)
        outer, self.settings = self.settings, settings
        self.scope.append(node.name)
        for item in node.body:
            self.visit(item)
        self.scope.pop()
        self.settings = outer

    def visit_Lambda(self, node):
        for default in [*node.args.defaults, *node.args.kw_defaults]:
            if default is not None:
                self.setting(default)
        self.visit(node.body)

    def visit_Expr(self, node):
        """A text on its own line is a docstring, which describes the code."""
        if not (isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)):
            self.visit(node.value)

    def visit_Assign(self, node):
        self.setting(node.value) if self.settings else self.visit(node.value)
        for target in node.targets:
            self.visit(target)

    def visit_AnnAssign(self, node):
        if node.value is not None:
            self.setting(node.value) if self.settings else self.visit(node.value)
        self.visit(node.target)

    def visit_Call(self, node):
        """The name of a configuration file in ``load("aermod")`` is a key. The parts of a joined path are paths."""
        function = node.func
        name = function.attr if isinstance(function, ast.Attribute) else getattr(function, "id", "")
        if name == "load" and len(node.args) == 1 and not node.keywords and self.fold(node.args[0]) in CONFIG_FILES:
            self.visit(function)
            return
        on_path = isinstance(function, ast.Attribute) and getattr(function.value, "attr", "") == "path"
        if name in ("joinpath", "with_name", "Path") or (name == "join" and on_path):
            for part in [*node.args, *(word.value for word in node.keywords if word.arg == "name")]:
                self.path_part(part)
        limits = SCHEMA_LIMITS if self.is_schema and name in SCHEMA_KINDS else set()
        outer, node.keywords = node.keywords, [word for word in node.keywords if word.arg not in limits]
        self.generic_visit(node)
        node.keywords = outer

    def visit_keyword(self, node):
        self.visit(node.value) if node.arg == "axis" else self.setting(node.value)

    def path_part(self, node):
        """A folder or file name that looks like an ordinary word by itself."""
        name = self.fold(node)
        if isinstance(name, str) and re.search(r"[A-Za-z0-9]", name) and not self.classify(name, node):
            self.add(name, node, "path")

    def setting(self, node):
        """A value that is given a name. There even a small number is a choice."""
        if isinstance(node, ast.Dict):
            items = [item for item in [*node.keys, *node.values] if item is not None]
        elif isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            items = node.elts
        elif isinstance(node, ast.IfExp):
            self.visit(node.test)
            items = [node.body, node.orelse]
        else:
            value = self.fold(node) if not isinstance(node, ast.Name) else None
            if isinstance(value, (int, float)) and value in SMALL and not self.uses_name(node):
                self.add(value, node, "number")
            else:
                self.visit(node)
            return
        for item in items:
            self.setting(item)

    def generic_visit(self, node):
        value = None if isinstance(node, ast.Name) else self.fold(node)
        looks_like = self.classify(value, node)
        if looks_like:
            self.add(value, node, looks_like)
            if not isinstance(node, ast.JoinedStr):
                return
        if isinstance(node, ast.JoinedStr):
            for part in node.values:
                if isinstance(part, ast.FormattedValue):
                    self.visit(part.value)
            return
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            self.path_part(node.right)
        super().generic_visit(node)

    @staticmethod
    def uses_name(node):
        return any(
            isinstance(part, ast.Name) and isinstance(part.ctx, ast.Load) and part.id not in ("int", "float")
            for part in ast.walk(node)
        )

    def from_small(self, node):
        parts = [self.fold(part) for part in ast.walk(node) if isinstance(part, (ast.Name, ast.Constant))]
        return all(part in SMALL for part in parts if isinstance(part, (int, float)))

    def classify(self, value, node):
        """What a constant looks like, or None when it needs no reason."""
        if isinstance(value, (int, float)):
            # A number met through a name is read where the name is given its value, unless that is a small one.
            passed = value in SMALL or (self.uses_name(node) and not self.from_small(node))
            return None if passed else "number"
        if not isinstance(value, str):
            return None
        for name, shape in SHAPES.items():
            if shape.search(value):
                return name
        if value in self.words or (self.names and self.names.search(value)):
            return "configured text"
        numbers = [float("".join(groups)) for groups in NUMBER.findall(value)]
        return "number in text" if any(number not in SMALL for number in numbers) else None

    def add(self, value, node, looks_like):
        # Python writes no decimal digits for a number of several thousand.
        long = isinstance(value, int) and value.bit_length() > 1000
        written = value if isinstance(value, str) else hex(value) if long else repr(value)
        self.found.append(Found(self.file, ".".join(self.scope) or "<module>", written, node.lineno, looks_like))


def scan(package, words):
    """The literals that need a reason, in every module of the package at any depth."""
    found = []
    for path in sorted(Path(package).rglob("*.py")):
        name = path.relative_to(package).as_posix()
        if name.split("/")[0] not in EXEMPT:
            found += Reader(name, ast.parse(path.read_bytes()), words).found
    return found


# ---------------------------------------------------------------- the allowlist


def entry_problem(entry):
    """What is wrong with an allowlist entry, or None."""
    unknown = entry.keys() - {"file", "scope", "values", "kind", "topic", "reason"}
    if unknown:
        return f"has the unknown field {sorted(unknown)[0]}"
    for field in ("file", "scope", "reason"):
        if not isinstance(entry.get(field), str) or not entry[field].strip():
            return f"has no {field}"
    values = entry.get("values")
    if not isinstance(values, dict) or not values or not all(type(n) is int and n > 0 for n in values.values()):
        return "needs values, each with the number of times it is used"
    if ("kind" in entry) == ("topic" in entry):
        return "needs either kind or topic"
    if "kind" in entry and str(entry["kind"]) not in KINDS:
        return f"has the unknown kind {entry['kind']!r}"
    if entry.get("kind") == "layout" and entry["file"] != LAYOUT_FILE:
        return f"has the kind 'layout', which only {LAYOUT_FILE} may use"
    place = re.match(r"([a-z0-9_]+)\.toml(?: \[|, )\S", str(entry.get("topic", "")))
    if "topic" in entry and not (place and place[1] in CONFIG_FILES):
        return "has a topic that names no configuration file"
    return None


def compare(found, entries):
    """The literals without an entry, and the entries that match nothing.

    An entry covers a value in one function, as often as it says and no more,
    so a second use of the same number needs a look of its own.
    """
    uses = defaultdict(list)
    for item in found:
        uses[item.file, item.scope, item.value].append(item)
    stale = []
    for entry in entries:
        for value, count in entry["values"].items():
            left = uses[entry["file"], entry["scope"], value]
            if len(left) < count:
                stale.append(f"{entry['file']} in {entry['scope']}: {value!r}, {count} listed and {len(left)} found")
            del left[:count]
    return [str(item) for items in uses.values() for item in items], stale


def read_allowlist(path):
    return tomllib.loads(Path(path).read_text(encoding="utf-8")).get("entry", [])


def test_package_holds_no_unlisted_case_value():
    entries = read_allowlist(ALLOWLIST)
    problems = [
        f"entry {i} ({e.get('file')}, {e.get('scope')}) {entry_problem(e)}"
        for i, e in enumerate(entries, 1)
        if entry_problem(e)
    ]
    assert not problems, "\n".join(problems)
    new, stale = compare(scan(PACKAGE, config_words(CONFIG_DIR)), entries)
    lines = ["Values written in the code and not in hardcoded_allowlist.toml:", *new] if new else []
    lines += ["Entries of hardcoded_allowlist.toml that match nothing in the code:", *stale] if stale else []
    assert not lines, "\n".join(lines)


# ---------------------------------------------------------------- the scan itself


@pytest.fixture
def read(tmp_path):
    """Scan a package of the given modules, with a small configuration beside it."""
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "site.toml").write_text(
        '[station]\nname = "Mill Creek"\n[[unit]]\nid = "PUMP"\n', encoding="utf-8"
    )

    def run(modules):
        for name, text in ({"case.py": modules} if isinstance(modules, str) else modules).items():
            path = tmp_path / "package" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return scan(tmp_path / "package", config_words(tmp_path / "config"))

    return run


def values(found):
    return [item.value for item in found]


@pytest.mark.parametrize(
    "line, value, looks_like",
    [
        ("height = 13.5", "13.5", "number"),
        ("low = -40", "-40", "number"),
        ("where = 'https://example.org/data'", "https://example.org/data", "address"),
        ("where = 'data.example.org'", "data.example.org", "address"),
        ("station = '123456-99999'", "123456-99999", "station"),
        ("station = 'CAM00012345'", "CAM00012345", "station"),
        ("folder = 'C:/runs'", "C:/runs", "path"),
        ("table = 'rates.csv'", "rates.csv", "path"),
        ("table = root / 'rates'", "rates", "path"),
        ("option = 'CO MODELOPT DFAULT'", "CO MODELOPT DFAULT", "method"),
        ("label = 'Tier 1, total conversion'", "Tier 1, total conversion", "method"),
        ("name = 'T-bound'", "T-bound", "scenario"),
        ("name = 'Mill Creek'", "Mill Creek", "configured text"),
        ("text = 'mean of 2031 to 2033'", "mean of 2031 to 2033", "number in text"),
        ("text = 'the 98th percentile'", "the 98th percentile", "number in text"),
        ("data = b'year 2031'", "year 2031", "number in text"),
        ("title = 'Baseline at Mill Creek'", "Baseline at Mill Creek", "configured text"),
        ("run = 'met_2031'", "met_2031", "number in text"),
        ("run = 'G1L100'", "G1L100", "number in text"),
        ("size = '60.5x40.5'", "60.5x40.5", "number in text"),
        ("flow = '5m3/h'", "5m3/h", "number in text"),
        ("ink = '#898781'", "#898781", "colour"),
        ("ink = '1F4E9E'", "1F4E9E", "colour"),
        ("option = 'LOWWIND3'", "LOWWIND3", "method"),
        ("table = root.joinpath('rates')", "rates", "path"),
        ("table = os.path.join(root, 'rates')", "rates", "path"),
        ("table = Path('rates')", "rates", "path"),
        ("run = 'met-2031'", "met-2031", "number in text"),
        ("run = '2031_met'", "2031_met", "number in text"),
        ("size = '60x40 m'", "60x40 m", "number in text"),
        ("key = 'PUMP_rate'", "PUMP_rate", "configured text"),
        ("ink = '#abc'", "#abc", "colour"),
        ("tag = 'load_75_pct'", "load_75_pct", "number in text"),
        ("tag = 'near_25m'", "near_25m", "number in text"),
        ("tag = 'stack_25'", "stack_25", "number in text"),
        ("zone = 'UTC-8'", "UTC-8", "number in text"),
        ("zone = 'Pacific Standard Time'", "Pacific Standard Time", "scenario"),
        ("fuel = 'No. 2 diesel'", "No. 2 diesel", "scenario"),
        ("method = 'run_OLM_hourly'", "run_OLM_hourly", "method"),
        ("table = root.with_name('rates')", "rates", "path"),
        ("table = root.with_name(name='rates')", "rates", "path"),
        ("tag = 'stack_5_m'", "stack_5_m", "number in text"),
        ("tag = 'Runs stack_25.'", "Runs stack_25.", "number in text"),
        ("tag = 'fuel_diesel'", "fuel_diesel", "scenario"),
        ("table = 'met/raw-data'", "met/raw-data", "path"),
        ("table = 'station.rpt'", "station.rpt", "path"),
        ("table = 'runs/output'", "runs/output", "path"),
        ("where = 'HTTPS://host.invalid'", "HTTPS://host.invalid", "address"),
        ("text = 'above .25 ug/m3'", "above .25 ug/m3", "number in text"),
        ("station = 'CAABC123456'", "CAABC123456", "station"),
        ("option = 'FASTALL'", "FASTALL", "method"),
        ("hours = make(5400).load('site')", "5400", "number"),
        ("hours = load('site', limit=8400)", "8400", "number"),
        ("data = np.load('site', offset=4096)", "4096", "number"),
    ],
)
def test_planted_value_is_found(read, line, value, looks_like):
    found = read(f"def run(root):\n    {line}\n")
    assert [(item.file, item.scope, item.value, item.line, item.looks_like) for item in found] == [
        ("case.py", "run", value, 2, looks_like)
    ]


@pytest.mark.parametrize(
    "text, value",
    [
        ("u = ('https:'\n     '//example.org')", "https://example.org"),
        ("u = 'https:' + \\\n    '//example.org'", "https://example.org"),
        ("u = '{}//{}'.format('https:', 'example.org')", "https://example.org"),
        ("u = '{a}//example.org'.format(a='https:')", "https://example.org"),
        ("u = '%s//%s' % ('https:', 'example.org')", "https://example.org"),
        ("u = '-'.join(['123456', '99999'])", "123456-99999"),
        ("a = 'https:'\nb = '//example'\nu = f'{a}{b}.org/x'", "https://example.org/x"),
        ("a = 'Mill'\nu = a + ' ' + 'Creek'", "Mill Creek"),
        ("n = 1 + 2 + 2 * 2", "7"),
        ("n = int('4' + '2')", "42"),
        ("p = Path('runs') / 'rates.csv'", "runs/rates.csv"),
        ("a, b = 'Mill', ' Creek'\nu = a + b", "Mill Creek"),
        ("a = b = 'DFA'\nu = a + 'ULT'", "DFAULT"),
        ("u = f'E{1:06d}'", "E000001"),
    ],
)
def test_value_in_pieces_is_read_whole(read, text, value):
    assert value in values(read(text))


def test_every_layer_is_read_and_checks_are_exempt(read):
    found = read(
        {
            "a.py": "x = 31",
            "models/deep/b.py": "x = 32",
            "checks.py": "x = 33",
            "checks/hand.py": "x = 34",
            "models/checks.py": "x = 35",
            "checks_more.py": "x = 36",
        }
    )
    assert sorted(values(found)) == ["31", "32", "35", "36"]


def test_small_numbers_are_read_where_they_are_named(read):
    assert read("def f(x):\n    return x[0] + 1, x[-1], x.sum(axis=1), 'part 2 of 2'\n") == []
    assert values(read("RANK = 2\ndef f(n=1):\n    return g(m=2)\nclass A:\n    k = 0\n")) == ["2", "1", "2", "0"]


def test_small_numbers_are_read_in_a_choice_and_in_what_they_make(read):
    assert values(read("LIMIT = 2 if FLAG else 1\n")) == ["2", "1"]
    assert values(read("def f():\n    n = 2\n    return n * 2\n")) == ["4"]
    assert values(read("def f():\n    n = 3\n    return n + 2\n")) == ["3"]


def test_docstrings_keys_and_plain_words_are_passed(read):
    assert read('"""Runs 2031."""\nX = load("site")\nY = "PM2.5 in m3/h"\nZ = "utf-8"\nON = True\n') == []
    assert read('def f(x):\n    return "{0.name}".format("x"), "one creek", f"{x:.3f}"\n') == []


def test_file_with_a_byte_order_mark_or_another_encoding_is_read(read, tmp_path):
    assert values(read("\ufeffX = 31\n")) == ["31"]
    (tmp_path / "package" / "case.py").write_bytes("# coding: latin-1\nX = '31 \u00b5g'\n".encode("latin-1"))
    assert values(scan(tmp_path / "package", set())) == ["31 \u00b5g"]


def test_number_with_thousands_of_digits_is_read(read):
    assert values(read("X = 0x" + "f" * 3600 + "\n")) == ["0x" + "f" * 3600]


def test_number_too_long_to_work_out_is_read_in_parts(read):
    assert set(values(read("X = ((10**20)**20)**20\n"))) >= {"20"}


def test_schema_limits_are_passed_only_in_the_schema(read):
    line = "K = Number('m', low=3, high=90)\nN = 45\nM = Number('m', default=7)\n"
    assert values(read({"schema.py": line})) == ["45", "7"]
    assert values(read({"schema.py": "K = dict(low=3)\n", "models/schema.py": ""})) == ["3"]
    assert values(read({"schema.py": "", "models/schema.py": line})) == ["3", "90", "45", "7"]


def entry(**fields):
    return {
        "file": "case.py",
        "scope": "run",
        "values": {"24": 1},
        "kind": "calendar",
        "reason": "Hours in a day.",
    } | fields


def test_listed_value_passes_as_often_as_it_is_listed(read):
    found = read("def run(x):\n    return x / 24, x * 24\n")
    assert compare(found, [entry(values={"24": 2})]) == ([], [])
    new, stale = compare(found, [entry()])
    assert (len(new), stale) == (1, [])
    assert "case.py:2 in run: '24'" in new[0]
    assert len(compare(found, [entry(scope="other")])[0]) == 2


def test_stale_entry_is_reported(read):
    found = read("def run(x):\n    return x / 24\n")
    new, stale = compare(found, [entry(values={"24": 1, "60": 1})])
    assert new == []
    assert stale == ["case.py in run: '60', 1 listed and 0 found"]
    assert len(compare(found, [entry(), entry(file="gone.py")])[1]) == 1


@pytest.mark.parametrize(
    "fields, problem",
    [
        ({"reason": " "}, "has no reason"),
        ({"kind": "other"}, "unknown kind"),
        ({"kind": "layout"}, "which only plots.py may use"),
        ({"kind": ["unit"]}, "unknown kind"),
        ({"topic": "site.toml [run] hours"}, "either kind or topic"),
        ({"values": {}}, "needs values"),
        ({"values": {"24": True}}, "needs values"),
        ({"note": "x"}, "unknown field note"),
    ],
)
def test_incomplete_entry_is_refused(fields, problem):
    assert entry_problem(entry()) is None
    assert problem in entry_problem(entry(**fields))


@pytest.mark.parametrize(
    "place", [[".toml"], "bad.tomlx [table]", "typo.toml [table]", "site.toml", "site.toml ", "the configuration"]
)
def test_topic_names_a_file_and_a_place(place):
    fields = entry(topic="site.toml [table] key")
    del fields["kind"]
    assert entry_problem(fields) is None
    assert entry_problem(fields | {"topic": place}) == "has a topic that names no configuration file"
