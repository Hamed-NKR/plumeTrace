"""Files that are written whole or not at all."""

from pathlib import Path

import pytest

from plumetrace import config


@pytest.fixture
def kept(tmp_path):
    """A kept file from an earlier run."""
    path = tmp_path / "kept.txt"
    path.write_bytes(b"earlier\n")
    return path


def test_copy_has_lf_line_ends(kept, tmp_path):
    source = tmp_path / "source.txt"
    source.write_bytes(b"one\r\ntwo\r\n")
    config.keep_copy(source, kept)
    assert kept.read_bytes() == b"one\ntwo\n"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["kept.txt", "source.txt"]


@pytest.mark.parametrize("write", ["keep_copy", "write_csv"])
def test_interrupt_leaves_the_earlier_file(kept, tmp_path, monkeypatch, write):
    source = tmp_path / "source.txt"
    source.write_bytes(b"later\r\n" * 100)
    whole = Path.write_bytes

    def stop_half_way(path, content):
        whole(path, content[: len(content) // 2])
        raise KeyboardInterrupt

    monkeypatch.setattr(Path, "write_bytes", stop_half_way)
    with pytest.raises(KeyboardInterrupt):
        config.keep_copy(source, kept) if write == "keep_copy" else config.write_csv(kept, [{"a": 1}])
    assert kept.read_bytes() == b"earlier\n"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["kept.txt", "source.txt"]


def test_first_error_is_reported_when_the_second_file_is_held_too(kept, monkeypatch):
    def held(name):
        def refuse(path, *args, **kwargs):
            raise PermissionError(f"{name} refused")

        return refuse

    monkeypatch.setattr(config.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(Path, "replace", held("move"))
    monkeypatch.setattr(Path, "unlink", held("removal"))
    with pytest.raises(PermissionError, match="move refused"):
        config.write_csv(kept, [{"a": 1}])
    assert kept.read_bytes() == b"earlier\n"


def test_row_that_cannot_be_written_leaves_the_earlier_table(kept):
    with pytest.raises(ValueError, match="other"):
        config.write_csv(kept, [{"a": 1}, {"a": 2, "other": 3}])
    assert kept.read_bytes() == b"earlier\n"


def test_table_has_lf_line_ends_and_the_given_columns(tmp_path):
    path = tmp_path / "new" / "table.csv"
    config.write_csv(path, [{"a": "x, y", "b": "\u00b5g/m\u00b3"}, {"a": 1.5, "b": ""}], ["b", "a"])
    assert path.read_bytes() == 'b,a\n\u00b5g/m\u00b3,"x, y"\n,1.5\n'.encode()


@pytest.mark.parametrize(("failures", "written"), [(2, True), (3, False)])
def test_file_in_use_is_tried_again(kept, tmp_path, monkeypatch, failures, written):
    monkeypatch.setitem(config.load("runs")["placement"], "attempts", 3)
    monkeypatch.setitem(config.load("runs")["placement"], "wait_s", 0)
    replace, tries = Path.replace, []

    def in_use(path, target):
        tries.append(path)
        if len(tries) <= failures:
            raise PermissionError
        return replace(path, target)

    monkeypatch.setattr(Path, "replace", in_use)
    if written:
        config.write_whole(kept, b"later\n")
    else:
        with pytest.raises(PermissionError):
            config.write_whole(kept, b"later\n")
    assert len(tries) == 3
    assert kept.read_bytes() == (b"later\n" if written else b"earlier\n")
    assert [path.name for path in tmp_path.iterdir()] == ["kept.txt"]
