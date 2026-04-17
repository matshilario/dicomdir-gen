from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from dicomdir_gen.scan import InstanceInfo, scan_directory
from dicomdir_gen.validate import validate_series


def _codes(report):
    return {i.code for i in report.issues}


def test_clean_series_has_no_fatal(synthetic_ct_series: Path):
    rep = validate_series(scan_directory(synthetic_ct_series))
    assert rep.fatal == []
    assert len(rep.filtered) == 5


def test_empty_is_fatal():
    rep = validate_series([])
    assert any(i.code == "E001" for i in rep.fatal)


def test_localizer_is_skipped(synthetic_ct_series_with_localizer: Path):
    rep = validate_series(scan_directory(synthetic_ct_series_with_localizer))
    assert any(i.code == "W014" for i in rep.warnings)
    assert len(rep.filtered) == 5


def test_non_axial_iop_is_fatal(synthetic_ct_series: Path):
    insts = scan_directory(synthetic_ct_series)
    # força IOP não-axial (sagital)
    broken = [replace(i, image_orientation_patient=(0, 1, 0, 0, 0, -1)) for i in insts]
    rep = validate_series(broken)
    assert any(i.code == "E022" for i in rep.fatal)


def test_mixed_iop_is_fatal(synthetic_ct_series: Path):
    insts = scan_directory(synthetic_ct_series)
    insts[0] = replace(insts[0], image_orientation_patient=(1, 0, 0, 0, 1, 1e-3))
    rep = validate_series(insts)
    assert any(i.code == "E009" for i in rep.fatal)


def test_duplicate_ipp_is_fatal(synthetic_ct_series: Path):
    insts = scan_directory(synthetic_ct_series)
    insts[1] = replace(insts[1], image_position_patient=insts[0].image_position_patient)
    rep = validate_series(insts)
    assert any(i.code == "E011" for i in rep.fatal)


def test_multiple_patients_fatal(synthetic_ct_series: Path):
    insts = scan_directory(synthetic_ct_series)
    insts[0] = replace(insts[0], patient_id="OTHER")
    rep = validate_series(insts)
    assert any(i.code == "E002" for i in rep.fatal)


def test_missing_mandatory_tag_lenient(synthetic_ct_series: Path):
    insts = scan_directory(synthetic_ct_series)
    insts[0] = replace(insts[0], rescale_slope=None)
    rep_strict = validate_series(insts, strict=True)
    assert any(i.code == "E023" and i.severity == "fatal" for i in rep_strict.issues)
    rep_lenient = validate_series(insts, strict=False)
    assert all(i.severity != "fatal" or i.code != "E023" for i in rep_lenient.issues)


def test_photometric_monochrome1_degrades(synthetic_ct_series: Path):
    insts = scan_directory(synthetic_ct_series)
    insts[0] = replace(insts[0], photometric_interpretation="MONOCHROME1")
    rep = validate_series(insts, strict=False)
    assert any(i.code == "E010" and i.severity == "warning" for i in rep.issues)
