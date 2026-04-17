from __future__ import annotations

from pathlib import Path

import pydicom

from dicomdir_gen.cli import main


def test_cli_end_to_end(synthetic_ct_series: Path, tmp_path: Path):
    out = tmp_path / "out"
    rc = main([
        "--input", str(synthetic_ct_series),
        "--output", str(out),
        "--fileset-id", "E2E",
        "--strict",
    ])
    assert rc == 0
    assert (out / "DICOMDIR").is_file()
    ds = pydicom.dcmread(str(out / "DICOMDIR"))
    assert str(ds.FileSetID) == "E2E"


def test_cli_dry_run(synthetic_ct_series: Path, tmp_path: Path):
    out = tmp_path / "out"
    rc = main([
        "--input", str(synthetic_ct_series),
        "--output", str(out),
        "--dry-run",
    ])
    assert rc == 0
    assert not out.exists() or not (out / "DICOMDIR").exists()


def test_cli_missing_input_exits_2(tmp_path: Path):
    rc = main([
        "--input", str(tmp_path / "nope"),
        "--output", str(tmp_path / "out"),
    ])
    assert rc == 2
