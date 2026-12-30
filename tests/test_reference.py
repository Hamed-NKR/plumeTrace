import csv
import hashlib

import pytest

from plumetrace import reference as ref
from plumetrace.config import ROOT

# Every file is made up here, so the tests do not depend on the outputs of the case.

SETTINGS = r"""
folders = ["results", "figures", "models"]
tables = ["results/*.csv"]

[tolerance]
absolute = %s
relative = %s

[keys]
"results/t.csv" = ["source", "case"]
"results/extra.csv" = ["source"]

[[normalize]]
files = "models/*/run.out"
pattern = '(?m)^(DATE : )\d\d/\d\d/\d{4}'
replacement = '\g<1><date>'
"""

TABLE = "source,case,value,unit\ngen,low,100.0,g/s\nboiler,low,0.5,g/s\n"
RUN = "DATE : 01/02/2001\nresult 12/13/2004 5.0\n"


def put(root, path, text):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(text.encode("utf-8"))


def make(tmp_path, absolute="0.001", relative="0.0", table=TABLE):
    """A recorded reference of one table, one figure and one model output."""
    root = tmp_path / "case"
    put(root, "results/t.csv", table)
    put(root, "figures/a.png", "picture")
    put(root, "models/m/run.out", RUN)
    put(root, "reference/settings.toml", SETTINGS % (absolute, relative))
    ref.record(root)
    return root


def only(differences):
    assert len(differences) == 1, differences
    return differences[0]


def test_exact_match(tmp_path):
    assert ref.compare(make(tmp_path)) == []


@pytest.mark.parametrize("value", ["100.001", "99.999", "100.00", "1.0e2"])
def test_inside_tolerance(tmp_path, value):
    root = make(tmp_path)
    put(root, "results/t.csv", TABLE.replace("100.0", value))
    assert ref.compare(root) == []


def test_outside_tolerance(tmp_path):
    root = make(tmp_path)
    put(root, "results/t.csv", TABLE.replace("100.0", "100.0011"))
    found = only(ref.compare(root))
    assert found == ref.Difference(
        "value outside tolerance",
        "results/t.csv",
        "source=gen; case=low",
        "value",
        "100.0",
        "100.0011",
        "absolute 0.001, relative 0.0",
    )
    for part in ("results/t.csv", "source=gen", "column value", "100.0011", "absolute 0.001"):
        assert part in str(found)


def test_relative_tolerance(tmp_path):
    root = make(tmp_path, absolute="0.0", relative="0.01")
    put(root, "results/t.csv", TABLE.replace("100.0", "101.0"))
    assert ref.compare(root) == []
    put(root, "results/t.csv", TABLE.replace("100.0", "101.01"))
    assert only(ref.compare(root)).kind == "value outside tolerance"


def test_zero_tolerance_is_exact(tmp_path):
    root = make(tmp_path, absolute="0.0")
    put(root, "results/t.csv", TABLE.replace("100.0", "100.000"))
    assert ref.compare(root) == []  # the same number written differently
    # Beyond the precision of a float, so a float comparison would pass it.
    put(root, "results/t.csv", TABLE.replace("100.0", "100.00000000000000000001"))
    assert only(ref.compare(root)).kind == "value outside tolerance"


@pytest.mark.parametrize("value", ["n/a", "", "nan", "inf"])
def test_non_numeric_value(tmp_path, value):
    root = make(tmp_path)
    put(root, "results/t.csv", TABLE.replace("100.0", value))
    found = only(ref.compare(root))
    assert (found.kind, found.expected, found.found) == ("non-numeric value", "100.0", value)


def test_text_is_exact(tmp_path):
    root = make(tmp_path)
    put(root, "results/t.csv", TABLE.replace("100.0,g/s", "100.0,kg/h"))
    assert only(ref.compare(root)).kind == "text changed"


def test_every_cell_is_listed(tmp_path):
    root = make(tmp_path)
    put(root, "results/t.csv", TABLE.replace("100.0", "200.0").replace("0.5", "0.7"))
    assert [d.found for d in ref.compare(root)] == ["200.0", "0.7"]


def test_missing_and_new_file(tmp_path):
    root = make(tmp_path)
    (root / "figures/a.png").unlink()
    put(root, "figures/b.png", "picture")
    assert [(d.kind, d.path) for d in ref.compare(root)] == [
        ("missing file", "figures/a.png"),
        ("new file", "figures/b.png"),
    ]


def test_missing_table(tmp_path):
    root = make(tmp_path)
    (root / "results/t.csv").unlink()
    assert only(ref.compare(root)).kind == "missing file"


def test_changed_hashed_file(tmp_path):
    root = make(tmp_path)
    put(root, "figures/a.png", "other picture")
    found = only(ref.compare(root))
    assert (found.kind, found.path) == ("content changed", "figures/a.png")
    assert found.found == hashlib.sha256(b"other picture").hexdigest()


def test_run_date_is_normalized(tmp_path):
    root = make(tmp_path)
    put(root, "models/m/run.out", RUN.replace("01/02/2001", "03/04/2002"))
    assert ref.compare(root) == []


@pytest.mark.parametrize("old, new", [("5.0", "5.1"), ("12/13/2004", "12/14/2004"), ("DATE :", "DAY :")])
def test_only_the_run_date_is_normalized(tmp_path, old, new):
    root = make(tmp_path)
    put(root, "models/m/run.out", RUN.replace(old, new))
    assert only(ref.compare(root)).kind == "content changed"


def test_added_and_missing_column(tmp_path):
    root = make(tmp_path)
    put(root, "results/t.csv", "source,case,value,note\ngen,low,100.0,x\nboiler,low,0.5,y\n")
    assert [(d.kind, d.column) for d in ref.compare(root)] == [("missing column", "unit"), ("new column", "note")]


def test_added_column_alone(tmp_path):
    root = make(tmp_path)
    put(root, "results/t.csv", "source,case,value,unit,note\ngen,low,100.0,g/s,x\nboiler,low,0.5,g/s,y\n")
    found = only(ref.compare(root))
    assert (found.kind, found.column) == ("new column", "note")


def test_column_order(tmp_path):
    root = make(tmp_path)
    put(root, "results/t.csv", "case,source,value,unit\nlow,gen,100.0,g/s\nlow,boiler,0.5,g/s\n")
    assert only(ref.compare(root)).kind == "column order changed"


def test_missing_key_column(tmp_path):
    root = make(tmp_path)
    put(root, "results/t.csv", "source,value,unit\ngen,100.0,g/s\n")
    assert [d.kind for d in ref.compare(root)] == ["missing column", "rows not compared"]


def test_changed_row_key(tmp_path):
    root = make(tmp_path)
    put(root, "results/t.csv", TABLE.replace("gen,low,100.0", "gen,high,120.0"))
    differences = ref.compare(root)
    assert [d.kind for d in differences] == ["row key changed", "value outside tolerance"]
    assert differences[0].expected == "source=gen; case=low"
    assert differences[0].found == "source=gen; case=high"


def test_missing_and_new_row(tmp_path):
    root = make(tmp_path)
    put(root, "results/t.csv", "source,case,value,unit\ngen,low,100.0,g/s\n")
    found = only(ref.compare(root))
    assert (found.kind, found.key) == ("missing row", "source=boiler; case=low")
    assert "value=0.5" in found.expected
    put(root, "results/t.csv", TABLE + "pump,low,1.0,g/s\n")
    found = only(ref.compare(root))
    assert (found.kind, found.key) == ("new row", "source=pump; case=low")


def test_row_order(tmp_path):
    root = make(tmp_path)
    put(root, "results/t.csv", "source,case,value,unit\nboiler,low,0.5,g/s\ngen,low,100.0,g/s\n")
    assert [d.kind for d in ref.compare(root)] == ["row order changed"] * 2


def test_repeated_row_key_does_not_hide_other_rows(tmp_path):
    root = make(tmp_path)
    put(root, "results/t.csv", TABLE.replace("0.5", "0.7") + "gen,low,1.0,g/s\n")
    differences = ref.compare(root)
    assert [(d.kind, d.key) for d in differences] == [
        ("repeated row key", "source=gen; case=low"),
        ("value outside tolerance", "source=boiler; case=low"),
    ]
    assert differences[0].found == "2 rows"


def test_every_displaced_row_is_listed(tmp_path):
    header = "source,case,value,unit\n"
    rows = [f"{name},low,1.0,g/s\n" for name in "abcd"]
    root = make(tmp_path, table=header + "".join(rows))
    put(root, "results/t.csv", header + "".join(rows[i] for i in (1, 0, 3, 2)))
    assert [(d.kind, d.found) for d in ref.compare(root)] == [
        ("row order changed", f"source={name}; case=low") for name in "badc"
    ]


@pytest.mark.parametrize("value", ["100.0_", "1_00.0", " 100.0", "0x64"])
def test_malformed_number(tmp_path, value):
    root = make(tmp_path)
    put(root, "results/t.csv", TABLE.replace("100.0", value))
    assert only(ref.compare(root)).kind == "non-numeric value"


def test_short_row(tmp_path):
    root = make(tmp_path)
    put(root, "results/t.csv", TABLE + "pump,low\n")
    assert only(ref.compare(root)).kind == "unreadable table"


def test_empty_table(tmp_path):
    root = make(tmp_path, table="source,case,value,unit\n")
    assert ref.compare(root) == []
    put(root, "results/t.csv", TABLE)
    assert [d.kind for d in ref.compare(root)] == ["new row", "new row"]


def test_emptied_table(tmp_path):
    root = make(tmp_path)
    put(root, "results/t.csv", "source,case,value,unit\n")
    assert [d.kind for d in ref.compare(root)] == ["missing row", "missing row"]
    put(root, "results/t.csv", "")
    assert [d.kind for d in ref.compare(root)] == ["missing column"] * 4 + ["rows not compared"]


def test_altered_reference_copy(tmp_path):
    root = make(tmp_path)
    put(root, "reference/tables/results/t.csv", TABLE.replace("100.0", "200.0"))
    put(root, "results/t.csv", TABLE.replace("100.0", "200.0"))
    assert only(ref.compare(root)).kind == "reference copy altered"


def test_compare_without_a_reference(tmp_path):
    put(tmp_path, "reference/settings.toml", SETTINGS % (0, 0))
    with pytest.raises(ref.ReferenceSetError, match="no reference"):
        ref.compare(tmp_path)


def test_removed_row_key_setting_is_refused(tmp_path):
    root = make(tmp_path)
    settings = root / "reference/settings.toml"
    settings.write_bytes(settings.read_bytes().replace(b'"results/t.csv" = ["source", "case"]', b""))
    with pytest.raises(ref.ReferenceSetError, match="no row key"):
        ref.compare(root)


def test_negative_tolerance_is_refused(tmp_path):
    put(tmp_path, "reference/settings.toml", SETTINGS % ("-1.0", "0.0"))
    with pytest.raises(ref.ReferenceSetError, match="zero or positive"):
        ref.compare(tmp_path)


@pytest.mark.parametrize(
    "path, text, message",
    [
        ("results/other.csv", "a\n1\n", "no row key"),
        ("results/extra.csv", "source\nx\nx\n", "same key"),
        ("results/extra.csv", "value\n1\n", "key column"),
    ],
)
def test_record_refuses_a_table_it_cannot_key(tmp_path, path, text, message):
    put(tmp_path, "reference/settings.toml", SETTINGS % (0, 0))
    put(tmp_path, path, text)
    with pytest.raises(ref.ReferenceSetError, match=message):
        ref.record(tmp_path)
    assert not (tmp_path / "reference/manifest.csv").exists()


def snapshot(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in (root / "reference").rglob("*") if p.is_file()}


def code_from(error):
    return str(error.value).rsplit(" ", 1)[1]


def test_recording_again_needs_reason_and_code(tmp_path):
    root = make(tmp_path)
    with pytest.raises(ref.ReferenceSetError, match="nothing to record"):
        ref.record(root, reason="none")
    put(root, "results/t.csv", TABLE.replace("100.0", "200.0"))
    before = snapshot(root)
    with pytest.raises(ref.ReferenceSetError, match="needs a reason"):
        ref.record(root)
    with pytest.raises(ref.ReferenceSetError, match="needs a reason"):
        ref.record(root, reason="  ", confirm="x")
    with pytest.raises(ref.ReferenceSetError, match="Nothing was recorded") as error:
        ref.record(root, reason="new emission factor")
    assert "200.0" in str(error.value)
    with pytest.raises(ref.ReferenceSetError, match="Nothing was recorded"):
        ref.record(root, reason="new emission factor", confirm="0" * 12)
    assert snapshot(root) == before


def test_code_belongs_to_the_differences(tmp_path):
    root = make(tmp_path)
    put(root, "results/t.csv", TABLE.replace("100.0", "200.0"))
    with pytest.raises(ref.ReferenceSetError) as error:
        ref.record(root, reason="change")
    put(root, "results/t.csv", TABLE.replace("100.0", "300.0"))
    with pytest.raises(ref.ReferenceSetError, match="Nothing was recorded"):
        ref.record(root, reason="change", confirm=code_from(error))


def test_recording_again_keeps_old_and_new_values(tmp_path):
    root = make(tmp_path)
    for number, (value, reason) in enumerate([("200.0", "first change"), ("300.0", "second change")], start=1):
        put(root, "results/t.csv", TABLE.replace("100.0", value))
        with pytest.raises(ref.ReferenceSetError) as error:
            ref.record(root, reason=reason)
        accepted = ref.record(root, reason=reason, confirm=code_from(error))
        assert [d.found for d in accepted] == [value]
        assert ref.compare(root) == []
        entry = root / "reference/history" / f"{number:03d}"
        assert reason in (entry / "reason.txt").read_text(encoding="utf-8")
        with (entry / "differences.csv").open(newline="", encoding="utf-8") as handle:
            row = next(csv.DictReader(handle))
        assert (row["expected"], row["found"]) == (f"{number * 100}.0", value)
        assert f"{number * 100}.0" in (entry / "previous/tables/results/t.csv").read_text(encoding="utf-8")
        assert (entry / "previous/manifest.csv").exists()


def test_recording_drops_a_removed_table(tmp_path):
    root = make(tmp_path)
    (root / "results/t.csv").unlink()
    with pytest.raises(ref.ReferenceSetError) as error:
        ref.record(root, reason="table retired")
    ref.record(root, reason="table retired", confirm=code_from(error))
    assert ref.compare(root) == []
    assert not (root / "reference/tables/results/t.csv").exists()
    assert (root / "reference/history/001/previous/tables/results/t.csv").exists()


def test_deleted_manifest_does_not_allow_a_fresh_recording(tmp_path):
    root = make(tmp_path)
    (root / "reference/manifest.csv").unlink()
    with pytest.raises(ref.ReferenceSetError, match="Restore the reference from git"):
        ref.record(root)


# The shipped rules, on text laid out like the header of each model program's output.
HEADERS = {
    "models/aermod/u/summary.txt": "\f *** AERMOD - VERSION 1  ***  title ***   {d2}\n *** AERMET - VERSION  1 ***  title ***   {t}\n",
    "models/aerscreen/g/AERSCREEN.OUT": "\n AERSCREEN 1 / AERMOD 1      {d2}\n                        {t}\n",
    "models/bpip/bpip.out": " DATE : {d4}\n TIME : {tb}\n",
    "models/bpip/bpip.sum": " DATE : {d4}\n TIME : {tb}\n",
}
FIRST = {"d2": "01/02/01", "d4": "11/28/2001", "t": "02:06:32", "tb": " 2: 5: 6"}
LATER = {"d2": "12/31/02", "d4": " 1/ 5/2002", "t": "23:59:59", "tb": "12:45:10"}


@pytest.mark.parametrize("path", sorted(HEADERS))
def test_shipped_rules_remove_only_the_run_stamp(tmp_path, path):
    put(tmp_path, "reference/settings.toml", (ROOT / "reference/settings.toml").read_text(encoding="utf-8"))
    body = "value 1.0 on 03/04/05 at 01:00:00\n"
    put(tmp_path, path, HEADERS[path].format(**FIRST) + body)
    ref.record(tmp_path)
    put(tmp_path, path, HEADERS[path].format(**LATER) + body)
    assert ref.compare(tmp_path) == []
    put(tmp_path, path, HEADERS[path].format(**LATER) + body.replace("03/04/05", "03/04/06"))
    assert only(ref.compare(tmp_path)).kind == "content changed"


def test_passing_table_keeps_its_recorded_values(tmp_path):
    root = make(tmp_path)
    put(root, "results/t.csv", TABLE.replace("100.0", "100.0009"))
    put(root, "figures/a.png", "other picture")
    with pytest.raises(ref.ReferenceSetError) as error:
        ref.record(root, reason="new figure")
    ref.record(root, reason="new figure", confirm=code_from(error))
    assert (root / "reference/tables/results/t.csv").read_bytes() == TABLE.encode()
    put(root, "results/t.csv", TABLE.replace("100.0", "100.0018"))
    assert only(ref.compare(root)).kind == "value outside tolerance"


def test_code_covers_the_values_of_a_new_column(tmp_path):
    root = make(tmp_path)
    table = "source,case,value,unit,note\ngen,low,100.0,g/s,%s\nboiler,low,0.5,g/s,x\n"
    put(root, "results/t.csv", table % "1")
    with pytest.raises(ref.ReferenceSetError) as error:
        ref.record(root, reason="note column")
    put(root, "results/t.csv", table % "999")
    with pytest.raises(ref.ReferenceSetError, match="Nothing was recorded"):
        ref.record(root, reason="note column", confirm=code_from(error))


@pytest.mark.parametrize("damage, found", [("source\n", hashlib.sha256(b"source\n").hexdigest()), (None, "no copy")])
def test_damaged_reference_copy_is_not_recorded_over(tmp_path, damage, found):
    root = make(tmp_path)
    copy = root / "reference/tables/results/t.csv"
    if damage is None:
        copy.unlink()
    else:
        copy.write_bytes(damage.encode())
    assert only(ref.compare(root)).found == found
    before = snapshot(root)
    with pytest.raises(ref.ReferenceSetError, match="Restore"):
        ref.record(root, reason="replace it")
    assert snapshot(root) == before


@pytest.mark.parametrize(
    "path, text, old, new",
    [
        (
            "models/aermod/u/summary.txt",
            " *** AERMOD - VERSION 1 *** title 01/02/03 *** 11/28/26\n",
            "01/02/03",
            "04/05/06",
        ),
        (
            "models/aermod/u/summary.txt",
            " *** AERMET - VERSION 1 *** title 01:02:03 *** 02:06:32\n",
            "01:02:03",
            "04:05:06",
        ),
        (
            "models/aerscreen/g/AERSCREEN.OUT",
            " AERSCREEN 1 / AERMOD 1 11/28/26\n 02:06:32\n\n 03:00:00\n",
            "03:00:00",
            "04:00:00",
        ),
    ],
)
def test_shipped_rules_keep_other_dates_and_times(tmp_path, path, text, old, new):
    put(tmp_path, "reference/settings.toml", (ROOT / "reference/settings.toml").read_text(encoding="utf-8"))
    put(tmp_path, path, text)
    ref.record(tmp_path)
    put(tmp_path, path, text.replace(old, new))
    assert only(ref.compare(tmp_path)).kind == "content changed"


@pytest.mark.parametrize("damaged", [True, False])
def test_removed_table_with_a_bad_copy_is_not_recorded(tmp_path, damaged):
    root = make(tmp_path)
    (root / "results/t.csv").unlink()
    copy = root / "reference/tables/results/t.csv"
    if damaged:
        copy.write_bytes(b"source\n")
    else:
        copy.unlink()
    assert only(ref.compare(root)).kind == "reference copy altered"
    with pytest.raises(ref.ReferenceSetError, match="Restore"):
        ref.record(root, reason="table retired")


def test_code_covers_the_values_being_replaced(tmp_path):
    # Only the removed column differs between the two references, so the listed differences are the same.
    table = "source,case,value,unit\ngen,low,100.0,%s\n"
    listed, codes = [], []
    for name, unit in (("first", "g/s"), ("second", "kg/h")):
        root = make(tmp_path / name, table=table % unit)
        put(root, "results/t.csv", "source,case,value\ngen,low,100.0\n")
        listed.append(ref.compare(root))
        with pytest.raises(ref.ReferenceSetError) as error:
            ref.record(root, reason="no unit column")
        codes.append(code_from(error))
    assert listed[0] == listed[1]
    assert codes[0] != codes[1]


def test_column_order_with_an_added_column(tmp_path):
    root = make(tmp_path)
    put(root, "results/t.csv", "case,source,value,unit,note\nlow,gen,100.0,g/s,x\nlow,boiler,0.5,g/s,y\n")
    assert [d.kind for d in ref.compare(root)] == ["new column", "column order changed"]


def test_added_and_removed_rows_give_their_position(tmp_path):
    root = make(tmp_path)
    put(root, "results/t.csv", "source,case,value,unit\nboiler,low,0.5,g/s\npump,low,1.0,g/s\n")
    differences = ref.compare(root)
    assert [d.kind for d in differences] == ["missing row", "new row"]
    assert differences[0].expected.startswith("row 1: source=gen")
    assert differences[1].found.startswith("row 2: source=pump")


@pytest.mark.parametrize(
    "path, text",
    [
        ("models/bpip/bpip.inp", " DATE : 11/28/2026\n"),
        ("models/bpip/bpip.inp", " TIME : 02:06:32\n"),
        ("models/aerscreen/g/AERSCREEN.OUT", " AERSCREEN 1 / AERMOD 1 scenario\n 02:06:32\n"),
    ],
)
def test_shipped_rules_leave_inputs_and_undated_banners(tmp_path, path, text):
    put(tmp_path, "reference/settings.toml", (ROOT / "reference/settings.toml").read_text(encoding="utf-8"))
    put(tmp_path, path, text)
    ref.record(tmp_path)
    put(tmp_path, path, text.replace("2", "3"))
    assert only(ref.compare(tmp_path)).kind == "content changed"


def test_unlisted_reference_copy_is_reported_and_kept(tmp_path):
    root = make(tmp_path)
    manifest = root / "reference/manifest.csv"
    kept = [line for line in manifest.read_text(encoding="utf-8").splitlines() if "results/t.csv" not in line]
    manifest.write_bytes(("\n".join(kept) + "\n").encode())
    (root / "results/t.csv").unlink()
    assert only(ref.compare(root)).kind == "reference copy altered"
    put(root, "figures/b.png", "picture")
    with pytest.raises(ref.ReferenceSetError, match="Restore"):
        ref.record(root, reason="new figure")
    assert (root / "reference/tables/results/t.csv").exists()


def test_row_positions_count_repeated_rows(tmp_path):
    root = make(tmp_path)
    put(root, "results/t.csv", TABLE + "gen,low,1.0,g/s\npump,low,1.0,g/s\n")
    new = [d for d in ref.compare(root) if d.kind == "new row"]
    assert only(new).found.startswith("row 4:")


def test_tolerance_holds_beyond_the_default_precision(tmp_path):
    root = make(tmp_path, absolute="0.001")
    put(root, "results/t.csv", TABLE.replace("100.0", "100.001" + "0" * 120 + "1"))
    assert only(ref.compare(root)).kind == "value outside tolerance"


def test_shipped_rules_do_not_take_a_placeholder_for_a_date(tmp_path):
    put(tmp_path, "reference/settings.toml", (ROOT / "reference/settings.toml").read_text(encoding="utf-8"))
    path = "models/aerscreen/g/AERSCREEN.OUT"
    put(tmp_path, path, " AERSCREEN 1 / AERMOD 1 11/28/26\n 01:23:45\n")
    ref.record(tmp_path)
    put(tmp_path, path, " AERSCREEN 1 / AERMOD 1 <date>\n 02:34:56\n")
    assert only(ref.compare(tmp_path)).kind == "content changed"


def test_recording_leaves_a_copy_that_appears_after_the_checks(tmp_path, monkeypatch):
    root = make(tmp_path)
    put(root, "figures/b.png", "picture")
    with pytest.raises(ref.ReferenceSetError) as error:
        ref.record(root, reason="new figure")
    keep = ref._keep_history

    def keep_then_add(*arguments):
        keep(*arguments)
        put(root, "reference/tables/results/late.csv", "a\n1\n")

    monkeypatch.setattr(ref, "_keep_history", keep_then_add)
    ref.record(root, reason="new figure", confirm=code_from(error))
    assert (root / "reference/tables/results/late.csv").exists()


@pytest.mark.parametrize(
    "path, text, stamp, marker",
    [
        ("models/aerscreen/g/AERSCREEN.OUT", " AERSCREEN 1 / AERMOD 1 11/28/26\n 01:23:45\n", "01:23:45", "<time>"),
        ("models/aerscreen/g/AERSCREEN.OUT", " AERSCREEN 1 / AERMOD 1 11/28/26\n 01:23:45\n", "11/28/26", "<date>"),
        ("models/bpip/bpip.out", " DATE : 11/28/2026\n", "11/28/2026", "<date>"),
    ],
)
def test_shipped_rules_do_not_take_a_marker_for_a_stamp(tmp_path, path, text, stamp, marker):
    put(tmp_path, "reference/settings.toml", (ROOT / "reference/settings.toml").read_text(encoding="utf-8"))
    put(tmp_path, path, text)
    ref.record(tmp_path)
    put(tmp_path, path, text.replace(stamp, marker))
    assert only(ref.compare(tmp_path)).kind == "content changed"


def test_tolerance_is_read_as_written(tmp_path):
    root = make(tmp_path, absolute="0.00099999999999999999")
    put(root, "results/t.csv", TABLE.replace("100.0", "100.001"))
    assert only(ref.compare(root)).kind == "value outside tolerance"


@pytest.mark.parametrize("value", ["1e999999999", "-1e999999999", "1e-999999999", "1e400"])
def test_number_beyond_the_float_range(tmp_path, value):
    root = make(tmp_path)
    put(root, "results/t.csv", TABLE.replace("100.0", value))
    assert only(ref.compare(root)).kind == "non-numeric value"


def test_zero_with_a_huge_exponent_is_zero(tmp_path):
    root = make(tmp_path, table=TABLE.replace("100.0", "0.0"))
    put(root, "results/t.csv", TABLE.replace("100.0", "0e-999999999"))
    assert ref.compare(root) == []
    put(root, "results/t.csv", TABLE.replace("100.0", "0e999999999"))
    assert ref.compare(root) == []


def test_a_second_recording_is_refused_while_one_runs(tmp_path, monkeypatch):
    root = make(tmp_path)
    put(root, "results/t.csv", TABLE.replace("100.0", "200.0"))
    with pytest.raises(ref.ReferenceSetError) as error:
        ref.record(root, reason="change")
    code = code_from(error)
    keep = ref._keep_history

    def overlap(*arguments):
        with pytest.raises(ref.ReferenceSetError, match="another recording"):
            ref.record(root, reason="change", confirm=code)
        return keep(*arguments)

    monkeypatch.setattr(ref, "_keep_history", overlap)
    ref.record(root, reason="change", confirm=code)
    assert not (root / "reference/recording.lock").exists()
    accepted = root / "reference/history/001/accepted_manifest.csv"
    assert accepted.read_bytes() == (root / "reference/manifest.csv").read_bytes()


@pytest.mark.parametrize("late", ["figures/b.png", "results/extra.csv"])
def test_recording_does_not_touch_a_copy_that_appears_at_a_changed_path(tmp_path, monkeypatch, late):
    root = make(tmp_path)
    put(root, late, "source\nx\n")
    with pytest.raises(ref.ReferenceSetError) as error:
        ref.record(root, reason="new file")
    keep = ref._keep_history

    def keep_then_add(*arguments):
        keep(*arguments)
        put(root, f"reference/tables/{late}", "theirs")

    monkeypatch.setattr(ref, "_keep_history", keep_then_add)
    if late.endswith(".csv"):
        with pytest.raises(FileExistsError):
            ref.record(root, reason="new file", confirm=code_from(error))
    else:
        ref.record(root, reason="new file", confirm=code_from(error))
    assert (root / f"reference/tables/{late}").read_text(encoding="utf-8") == "theirs"


@pytest.mark.parametrize("value", ["1e9999999999999999999", "1e-9999999999999999999"])
def test_exponent_too_large_for_decimal_does_not_stop_the_comparison(tmp_path, value):
    root = make(tmp_path)
    put(root, "results/t.csv", TABLE.replace("100.0", value).replace("0.5", "0.7"))
    assert [d.kind for d in ref.compare(root)] == ["non-numeric value", "value outside tolerance"]


def test_marker_and_stamp_that_change_places(tmp_path):
    put(tmp_path, "reference/settings.toml", (ROOT / "reference/settings.toml").read_text(encoding="utf-8"))
    stamped, marked = " DATE : 11/28/2026\n", " DATE : <date>\n"
    put(tmp_path, "models/bpip/bpip.out", stamped + marked)
    ref.record(tmp_path)
    put(tmp_path, "models/bpip/bpip.out", marked + stamped)
    assert only(ref.compare(tmp_path)).kind == "content changed"


def test_wider_tolerance_is_a_difference_that_needs_a_reason(tmp_path):
    root = make(tmp_path)
    put(root, "reference/settings.toml", SETTINGS % ("0.001", "1.0"))
    put(root, "results/t.csv", TABLE.replace("100.0", "150.0"))
    found = only(ref.compare(root))
    assert (found.kind, found.path) == ("content changed", "settings.toml")
    with pytest.raises(ref.ReferenceSetError, match="needs a reason"):
        ref.record(root)


def test_tolerance_and_its_recorded_file_come_from_one_read(tmp_path, monkeypatch):
    root = make(tmp_path)
    before = (root / "reference/settings.toml").read_bytes()
    put(root, "reference/settings.toml", SETTINGS % ("0.001", "1.0"))
    put(root, "results/t.csv", TABLE.replace("100.0", "150.0"))
    read = ref._files

    def restored_meanwhile(*args):
        (root / "reference/settings.toml").write_bytes(before)
        return read(*args)

    monkeypatch.setattr(ref, "_files", restored_meanwhile)
    assert only(ref.compare(root)).path == "settings.toml"


def test_changed_key_column_can_be_reported_and_recorded(tmp_path):
    root = make(tmp_path)
    settings = root / "reference/settings.toml"
    settings.write_bytes(settings.read_bytes().replace(b'["source", "case"]', b'["source", "load"]'))
    put(root, "results/t.csv", TABLE.replace("case", "load"))
    assert [d.kind for d in ref.compare(root)] == [
        "missing column",
        "new column",
        "rows not compared",
        "content changed",
    ]
    with pytest.raises(ref.ReferenceSetError) as error:
        ref.record(root, reason="renamed column")
    ref.record(root, reason="renamed column", confirm=code_from(error))
    assert ref.compare(root) == []


@pytest.mark.parametrize("removed", [False, True])
def test_copy_edited_during_a_recording_is_left_as_it_is(tmp_path, monkeypatch, removed):
    root = make(tmp_path)
    if removed:
        (root / "results/t.csv").unlink()
    else:
        put(root, "results/t.csv", TABLE.replace("100.0", "200.0"))
    with pytest.raises(ref.ReferenceSetError) as error:
        ref.record(root, reason="change")
    keep = ref._keep_history

    def keep_then_edit(*arguments):
        keep(*arguments)
        put(root, "reference/tables/results/t.csv", "edited")

    monkeypatch.setattr(ref, "_keep_history", keep_then_edit)
    with pytest.raises(ref.ReferenceSetError, match="left as it is"):
        ref.record(root, reason="change", confirm=code_from(error))
    assert (root / "reference/tables/results/t.csv").read_text(encoding="utf-8") == "edited"


def test_recovery_after_an_interruption_before_the_manifest(tmp_path, monkeypatch):
    root = make(tmp_path)
    put(root, "results/extra.csv", "source\nx\n")
    with pytest.raises(ref.ReferenceSetError) as error:
        ref.record(root, reason="new table")
    write = ref.write_csv

    def stop_at_manifest(path, *arguments):
        if path.name == "manifest.csv.new":
            raise KeyboardInterrupt
        write(path, *arguments)

    monkeypatch.setattr(ref, "write_csv", stop_at_manifest)
    with pytest.raises(KeyboardInterrupt):
        ref.record(root, reason="new table", confirm=code_from(error))
    monkeypatch.undo()
    with pytest.raises(ref.ReferenceSetError, match="move it out"):
        ref.record(root, reason="new table")
    (root / "reference/tables/results/extra.csv").unlink()
    with pytest.raises(ref.ReferenceSetError) as again:
        ref.record(root, reason="new table")
    ref.record(root, reason="new table", confirm=code_from(again))
    assert ref.compare(root) == []


def test_compare_step_fails_on_a_difference(tmp_path, monkeypatch, capsys):
    root = make(tmp_path)
    monkeypatch.setattr(ref.config, "CASE", root)
    ref.print_differences()
    assert "the outputs match" in capsys.readouterr().out
    put(root, "results/t.csv", TABLE.replace("100.0", "101.0"))
    with pytest.raises(SystemExit, match="1 difference from the reference values"):
        ref.print_differences()
    assert "expected '100.0', found '101.0'" in capsys.readouterr().out


def test_record_step_accepts_only_with_the_printed_code(tmp_path, monkeypatch, capsys):
    root = make(tmp_path)
    monkeypatch.setattr(ref.config, "CASE", root)
    put(root, "results/t.csv", TABLE.replace("100.0", "101.0"))
    with pytest.raises(SystemExit, match="needs a reason"):
        ref.accept()
    with pytest.raises(SystemExit) as refused:
        ref.accept(reason="higher rate")
    assert "Nothing was recorded" in str(refused.value)
    ref.accept(reason="higher rate", confirm=str(refused.value).split()[-1])
    assert "1 difference accepted" in capsys.readouterr().out
    ref.print_differences()


def test_steps_report_a_missing_reference_in_words(tmp_path, monkeypatch):
    monkeypatch.setattr(ref.config, "CASE", tmp_path)
    for step in (ref.print_differences, ref.accept):
        with pytest.raises(SystemExit, match=r"settings\.toml is missing"):
            step()


def test_table_is_compared_with_the_copy_that_was_checked(tmp_path, monkeypatch):
    root = make(tmp_path)
    changed = TABLE.replace("100.0", "200.0")
    put(root, "results/t.csv", changed)
    copy = root / "reference/tables/results/t.csv"
    read, reads = type(root).read_bytes, []

    def replaced(path):
        content = read(path)
        if path == copy:  # the copy is changed as soon as it has been read
            reads.append(path)
            path.write_bytes(changed.encode())
        return content

    monkeypatch.setattr(type(root), "read_bytes", replaced)
    assert only(ref.compare(root)).kind == "value outside tolerance"
    assert len(reads) == 1


@pytest.mark.parametrize(
    ("path", "patterns", "kept"),
    [("results/t.csv", "[]", False), ("figures/a.png", '["results/*.csv", "figures/*"]', True)],
)
def test_other_kind_of_comparison_is_a_difference(tmp_path, path, patterns, kept):
    """A table that is to be compared by its hash, and a figure's place that is to hold a table."""
    root = make(tmp_path)
    put(root, path, TABLE)
    settings = (root / "reference/settings.toml").read_text().replace('["results/*.csv"]', patterns)
    settings = settings.replace("[keys]", '[keys]\n"figures/a.png" = ["source", "case"]')
    put(root, "reference/settings.toml", settings)
    assert [(d.kind, d.path) for d in ref.compare(root)] == [
        ("kind of comparison changed", path),
        ("content changed", "settings.toml"),
    ]
    with pytest.raises(ref.ReferenceSetError) as refused:
        ref.record(root, reason="another comparison")
    ref.record(root, reason="another comparison", confirm=str(refused.value).split()[-1])
    assert ref.compare(root) == []
    assert (root / "reference/tables" / path).exists() is kept
    put(root, path, TABLE.replace("100.0", "100.00"))
    assert [d.kind for d in ref.compare(root)] == ([] if kept else ["content changed"])


def test_repeated_line_of_the_manifest_is_refused(tmp_path):
    root = make(tmp_path)
    path = root / "reference/manifest.csv"
    lines = path.read_text().splitlines()
    path.write_text("\n".join([*lines, lines[1]]) + "\n")
    with pytest.raises(ref.ReferenceSetError, match="more than once"):
        ref.compare(root)


def test_manifest_that_changes_during_a_recording_stops_it(tmp_path, monkeypatch):
    root = make(tmp_path)
    put(root, "figures/a.png", "other picture")
    with pytest.raises(ref.ReferenceSetError) as refused:
        ref.record(root, reason="new picture")
    path = root / "reference/manifest.csv"
    confirmation = ref._confirmation

    def beside(*given):
        path.write_text(path.read_text().replace(hashlib.sha256(TABLE.encode()).hexdigest(), "0" * 64))
        return confirmation(*given)

    monkeypatch.setattr(ref, "_confirmation", beside)
    with pytest.raises(ref.ReferenceSetError, match="changed during the recording"):
        ref.record(root, reason="new picture", confirm=str(refused.value).split()[-1])
    assert not (root / "reference/history").exists()
