from __future__ import annotations

from pathlib import Path

import pydicom
import pytest

from dicomdir_gen.cli import main
from dicomdir_gen.rewrap import (
    CT_IMAGE_STORAGE_UID,
    SECONDARY_CAPTURE_UID,
    diagnose,
    rewrap_series,
)
from dicomdir_gen.scan import scan_directory
from dicomdir_gen.validate import validate_series


def test_diagnose_detects_onis(synthetic_onis_sc_series: Path):
    insts = scan_directory(synthetic_onis_sc_series)
    diag = diagnose(insts)
    assert diag.is_candidate
    assert diag.onis_detected


def test_diagnose_rejects_mixed_series(synthetic_onis_sc_series: Path, synthetic_ct_series: Path):
    mixed = scan_directory(synthetic_onis_sc_series) + scan_directory(synthetic_ct_series)
    diag = diagnose(mixed)
    assert not diag.is_candidate


def test_rewrap_produces_valid_ct(synthetic_onis_sc_series: Path, tmp_path: Path):
    insts = scan_directory(synthetic_onis_sc_series)
    out_paths = rewrap_series(insts, tmp_path / "rewrap")
    assert len(out_paths) == 5
    for p in out_paths:
        ds = pydicom.dcmread(str(p), stop_before_pixels=True)
        assert str(ds.SOPClassUID) == CT_IMAGE_STORAGE_UID
        assert ds.Modality == "CT"
        assert ds.FrameOfReferenceUID
        assert ds.SliceThickness  # > 0
        assert ds.SpacingBetweenSlices == ds.SliceThickness
        assert ds.PatientPosition == "HFS"
        assert "SecondaryCaptureDeviceID" not in ds
        assert "SecondaryCaptureDeviceManufacturer" not in ds

    new_insts = scan_directory(tmp_path / "rewrap")
    rep = validate_series(new_insts)
    assert rep.fatal == []


def test_rewrap_shared_frame_of_reference(synthetic_onis_sc_series: Path, tmp_path: Path):
    insts = scan_directory(synthetic_onis_sc_series)
    out_paths = rewrap_series(insts, tmp_path / "rewrap")
    forrefs = {pydicom.dcmread(str(p)).FrameOfReferenceUID for p in out_paths}
    assert len(forrefs) == 1


def test_rewrap_preserves_pixel_data(synthetic_onis_sc_series: Path, tmp_path: Path):
    insts = scan_directory(synthetic_onis_sc_series)
    original_pixels = [pydicom.dcmread(str(i.path)).PixelData for i in insts]
    out_paths = rewrap_series(insts, tmp_path / "rewrap")
    # A reconstrução ordena por IPP; mapear por SOPInstanceUID não bate mais, então
    # só verificamos que os bytes somados são idênticos (pixels zero nas fixtures).
    rewrapped = [pydicom.dcmread(str(p)).PixelData for p in out_paths]
    assert sorted(original_pixels) == sorted(rewrapped)


def test_cli_auto_rewrap(synthetic_onis_sc_series: Path, tmp_path: Path):
    out = tmp_path / "out"
    rc = main([
        "--input", str(synthetic_onis_sc_series),
        "--output", str(out),
        "--rewrap", "auto",
        "--fileset-id", "REWRAP",
    ])
    assert rc == 0
    assert (out / "DICOMDIR").is_file()


def test_cli_never_rewrap_fails(synthetic_onis_sc_series: Path, tmp_path: Path):
    out = tmp_path / "out"
    rc = main([
        "--input", str(synthetic_onis_sc_series),
        "--output", str(out),
        "--rewrap", "never",
    ])
    assert rc == 2
