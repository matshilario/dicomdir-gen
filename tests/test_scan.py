from __future__ import annotations

from pathlib import Path

import pytest

from dicomdir_gen.errors import InputError
from dicomdir_gen.scan import scan_directory


def test_scan_synthetic(synthetic_ct_series: Path):
    instances = scan_directory(synthetic_ct_series)
    assert len(instances) == 5
    assert all(i.sop_class_uid == "1.2.840.10008.5.1.4.1.1.2" for i in instances)
    uids = {i.sop_instance_uid for i in instances}
    assert len(uids) == 5


def test_scan_ignores_non_dicom(synthetic_ct_series: Path):
    (synthetic_ct_series / "notes.txt").write_text("hello")
    (synthetic_ct_series / "index.dir").write_text("garbage")
    instances = scan_directory(synthetic_ct_series)
    assert len(instances) == 5


def test_scan_missing_dir(tmp_path: Path):
    with pytest.raises(InputError):
        scan_directory(tmp_path / "doesnt_exist")


def test_scan_empty_dir(tmp_path: Path):
    d = tmp_path / "empty"
    d.mkdir()
    assert scan_directory(d) == []
