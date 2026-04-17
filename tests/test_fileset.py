from __future__ import annotations

from pathlib import Path

import pydicom
import pytest

from dicomdir_gen.errors import OverwriteError
from dicomdir_gen.fileset import build_and_write
from dicomdir_gen.reorg import plan_layout
from dicomdir_gen.scan import scan_directory
from dicomdir_gen.validate import validate_series


def _build(tmp_path: Path, synthetic_ct_series: Path, overwrite="backup") -> Path:
    insts = scan_directory(synthetic_ct_series)
    rep = validate_series(insts)
    assert not rep.fatal
    layout = plan_layout(rep.filtered)
    out = tmp_path / "out"
    return build_and_write(rep.filtered, layout, "TESTCT", out, overwrite=overwrite)


def test_dicomdir_is_created(synthetic_ct_series: Path, tmp_path: Path):
    path = _build(tmp_path, synthetic_ct_series)
    assert path.exists()
    assert path.name == "DICOMDIR"


def test_dicomdir_transfer_syntax_is_explicit_vr_le(synthetic_ct_series: Path, tmp_path: Path):
    path = _build(tmp_path, synthetic_ct_series)
    ds = pydicom.dcmread(str(path))
    assert str(ds.file_meta.TransferSyntaxUID) == "1.2.840.10008.1.2.1"
    assert str(ds.file_meta.MediaStorageSOPClassUID) == "1.2.840.10008.1.3.10"


def test_all_image_records_point_to_existing_files(synthetic_ct_series: Path, tmp_path: Path):
    path = _build(tmp_path, synthetic_ct_series)
    ds = pydicom.dcmread(str(path))
    images = [r for r in ds.DirectoryRecordSequence if r.DirectoryRecordType == "IMAGE"]
    assert len(images) == 5
    for rec in images:
        rel = Path(*[str(c) for c in rec.ReferencedFileID])
        assert (path.parent / rel).is_file()


def test_record_hierarchy_counts(synthetic_ct_series: Path, tmp_path: Path):
    path = _build(tmp_path, synthetic_ct_series)
    ds = pydicom.dcmread(str(path))
    types = [r.DirectoryRecordType for r in ds.DirectoryRecordSequence]
    assert types.count("PATIENT") == 1
    assert types.count("STUDY") == 1
    assert types.count("SERIES") == 1
    assert types.count("IMAGE") == 5


def test_fileset_id_written(synthetic_ct_series: Path, tmp_path: Path):
    path = _build(tmp_path, synthetic_ct_series)
    ds = pydicom.dcmread(str(path))
    assert str(ds.FileSetID) == "TESTCT"


def test_overwrite_fail_raises(synthetic_ct_series: Path, tmp_path: Path):
    _build(tmp_path, synthetic_ct_series)
    with pytest.raises(OverwriteError):
        _build(tmp_path, synthetic_ct_series, overwrite="fail")


def test_overwrite_backup_creates_bak(synthetic_ct_series: Path, tmp_path: Path):
    _build(tmp_path, synthetic_ct_series)
    _build(tmp_path, synthetic_ct_series, overwrite="backup")
    baks = list((tmp_path / "out").glob("DICOMDIR.bak.*"))
    assert baks
