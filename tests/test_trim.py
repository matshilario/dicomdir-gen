from __future__ import annotations

import io
from pathlib import Path

import pydicom
import pytest

from dicomdir_gen.cli import main
from dicomdir_gen.scan import scan_directory
from dicomdir_gen.trim import (
    apply_trim,
    interactive_select,
    list_slices,
    parse_index_spec,
    render_table,
    uniformity_report,
)


def test_parse_index_spec_ranges():
    assert parse_index_spec("1-3", 5) == {1, 2, 3}
    assert parse_index_spec("1,3,5", 5) == {1, 3, 5}
    assert parse_index_spec("1-2,4-5", 5) == {1, 2, 4, 5}
    assert parse_index_spec("", 5) == set()


def test_parse_index_spec_out_of_range():
    with pytest.raises(ValueError):
        parse_index_spec("6", 5)
    with pytest.raises(ValueError):
        parse_index_spec("0", 5)
    with pytest.raises(ValueError):
        parse_index_spec("abc", 5)


def test_list_slices_sorted_by_z(synthetic_ct_series: Path):
    insts = scan_directory(synthetic_ct_series)
    views = list_slices(insts)
    zs = [v.z_mm for v in views]
    assert zs == sorted(zs)
    assert [v.index for v in views] == [1, 2, 3, 4, 5]


def test_render_table_mentions_all(synthetic_ct_series: Path):
    views = list_slices(scan_directory(synthetic_ct_series))
    out = render_table(views)
    for v in views:
        assert v.path.name in out


def test_apply_trim(synthetic_ct_series: Path):
    insts = scan_directory(synthetic_ct_series)
    views = list_slices(insts)
    trimmed = apply_trim(insts, keep_indices={2, 3, 4}, views=views)
    assert len(trimmed) == 3
    kept = {i.path for i in trimmed}
    assert kept == {v.path for v in views if v.index in {2, 3, 4}}


def test_interactive_select_remove(synthetic_ct_series: Path):
    views = list_slices(scan_directory(synthetic_ct_series))
    stdin = io.StringIO("1,5\n")
    keep = interactive_select(views, stdin=stdin, stderr=io.StringIO())
    assert keep == {2, 3, 4}


def test_interactive_select_keep(synthetic_ct_series: Path):
    views = list_slices(scan_directory(synthetic_ct_series))
    stdin = io.StringIO("k 2-4\n")
    keep = interactive_select(views, stdin=stdin, stderr=io.StringIO())
    assert keep == {2, 3, 4}


def test_interactive_select_empty_keeps_all(synthetic_ct_series: Path):
    views = list_slices(scan_directory(synthetic_ct_series))
    stdin = io.StringIO("\n")
    keep = interactive_select(views, stdin=stdin, stderr=io.StringIO())
    assert keep == {1, 2, 3, 4, 5}


def test_uniformity_after_extremity_trim(synthetic_ct_series: Path):
    insts = scan_directory(synthetic_ct_series)
    views = list_slices(insts)
    # Remove primeira e última → restam 3 slices consecutivos → uniforme
    trimmed = apply_trim(insts, keep_indices={2, 3, 4}, views=views)
    info = uniformity_report(trimmed, trimmed[0].image_orientation_patient)
    assert info["uniform"]


def test_uniformity_after_middle_trim(synthetic_ct_series: Path):
    insts = scan_directory(synthetic_ct_series)
    views = list_slices(insts)
    # Remove fatia do meio → cria buraco
    trimmed = apply_trim(insts, keep_indices={1, 2, 4, 5}, views=views)
    info = uniformity_report(trimmed, trimmed[0].image_orientation_patient)
    assert not info["uniform"]


def test_cli_trim_keep_then_rewrap(synthetic_onis_sc_series: Path, tmp_path: Path):
    out = tmp_path / "out"
    rc = main([
        "--input", str(synthetic_onis_sc_series),
        "--output", str(out),
        "--trim-keep", "2-4",
        "--rewrap", "auto",
        "--fileset-id", "TRIM",
    ])
    assert rc == 0
    ds = pydicom.dcmread(str(out / "DICOMDIR"))
    images = [r for r in ds.DirectoryRecordSequence if r.DirectoryRecordType == "IMAGE"]
    assert len(images) == 3


def test_cli_list_slices(synthetic_ct_series: Path, tmp_path: Path, capsys):
    rc = main(["--input", str(synthetic_ct_series), "--list-slices"])
    assert rc == 0
    captured = capsys.readouterr()
    assert "Z (mm)" in captured.out
    for name in ["CT0001.dcm", "CT0005.dcm"]:
        assert name in captured.out
