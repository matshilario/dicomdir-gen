"""Fixtures compartilhadas entre testes."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pydicom
import pytest
from pydicom.dataset import Dataset, FileDataset, FileMetaDataset
from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian, generate_uid


def _make_ct_slice(
    path: Path,
    *,
    study_uid: str,
    series_uid: str,
    frame_of_reference_uid: str,
    patient_id: str,
    patient_name: str,
    study_id: str,
    instance_number: int,
    rows: int,
    columns: int,
    pixel_spacing: tuple[float, float],
    iop: tuple[float, ...],
    ipp: tuple[float, float, float],
    image_type: tuple[str, ...] = ("ORIGINAL", "PRIMARY", "AXIAL"),
    photometric: str = "MONOCHROME2",
    rescale_slope: float = 1.0,
    rescale_intercept: float = -1024.0,
) -> Path:
    file_meta = FileMetaDataset()
    file_meta.MediaStorageSOPClassUID = CTImageStorage
    file_meta.MediaStorageSOPInstanceUID = generate_uid()
    file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    file_meta.ImplementationClassUID = generate_uid()

    ds = FileDataset(str(path), {}, file_meta=file_meta, preamble=b"\0" * 128)
    ds.SOPClassUID = CTImageStorage
    ds.SOPInstanceUID = file_meta.MediaStorageSOPInstanceUID
    ds.StudyInstanceUID = study_uid
    ds.SeriesInstanceUID = series_uid
    ds.FrameOfReferenceUID = frame_of_reference_uid
    ds.PatientName = patient_name
    ds.PatientID = patient_id
    ds.PatientBirthDate = "19700101"
    ds.PatientSex = "O"
    ds.StudyID = study_id
    ds.StudyDate = "20260417"
    ds.StudyTime = "120000"
    ds.AccessionNumber = ""
    ds.ReferringPhysicianName = ""
    ds.SeriesNumber = 1
    ds.InstanceNumber = instance_number
    ds.Modality = "CT"
    ds.Manufacturer = "TEST"
    ds.Rows = rows
    ds.Columns = columns
    ds.PixelSpacing = list(pixel_spacing)
    ds.ImageOrientationPatient = list(iop)
    ds.ImagePositionPatient = list(ipp)
    ds.ImageType = list(image_type)
    ds.PhotometricInterpretation = photometric
    ds.SamplesPerPixel = 1
    ds.BitsAllocated = 16
    ds.BitsStored = 12
    ds.HighBit = 11
    ds.PixelRepresentation = 0
    ds.RescaleSlope = rescale_slope
    ds.RescaleIntercept = rescale_intercept
    ds.SpecificCharacterSet = "ISO_IR 100"
    ds.PixelData = (np.zeros((rows, columns), dtype=np.uint16)).tobytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    ds.save_as(str(path), enforce_file_format=True, little_endian=True, implicit_vr=False)
    return path


@pytest.fixture
def synthetic_ct_series(tmp_path: Path) -> Path:
    """5 fatias axiais 16x16, espaçamento 2.5 mm, série válida."""
    study = generate_uid()
    series = generate_uid()
    forref = generate_uid()
    d = tmp_path / "ct_in"
    positions = [-5.0, -2.5, 0.0, 2.5, 5.0]
    for idx, z in enumerate(positions, start=1):
        _make_ct_slice(
            d / f"CT{idx:04d}.dcm",
            study_uid=study,
            series_uid=series,
            frame_of_reference_uid=forref,
            patient_id="PHANTOM01",
            patient_name="TEST^PHANTOM",
            study_id="S001",
            instance_number=idx,
            rows=16,
            columns=16,
            pixel_spacing=(1.0, 1.0),
            iop=(1, 0, 0, 0, 1, 0),
            ipp=(0.0, 0.0, z),
        )
    return d


def _make_onis_sc_slice(
    path: Path,
    *,
    study_uid: str,
    series_uid: str,
    patient_id: str,
    patient_name: str,
    rows: int,
    columns: int,
    pixel_spacing: tuple[float, float],
    iop: tuple[float, ...],
    ipp: tuple[float, float, float],
) -> Path:
    """Imita o que o Onis 2.5 free gera: SC com geometria CT preservada."""
    from pydicom.uid import SecondaryCaptureImageStorage

    file_meta = FileMetaDataset()
    file_meta.MediaStorageSOPClassUID = SecondaryCaptureImageStorage
    file_meta.MediaStorageSOPInstanceUID = generate_uid()
    file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    file_meta.ImplementationClassUID = generate_uid()

    ds = FileDataset(str(path), {}, file_meta=file_meta, preamble=b"\0" * 128)
    ds.SOPClassUID = SecondaryCaptureImageStorage
    ds.SOPInstanceUID = file_meta.MediaStorageSOPInstanceUID
    ds.StudyInstanceUID = study_uid
    ds.SeriesInstanceUID = series_uid
    ds.PatientName = patient_name
    ds.PatientID = patient_id
    ds.Modality = "SC"
    ds.Rows = rows
    ds.Columns = columns
    ds.PixelSpacing = list(pixel_spacing)
    ds.ImageOrientationPatient = list(iop)
    ds.ImagePositionPatient = list(ipp)
    ds.ImageType = ["DERIVED", "SECONDARY"]
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.SamplesPerPixel = 1
    ds.BitsAllocated = 16
    ds.BitsStored = 12
    ds.HighBit = 11
    ds.PixelRepresentation = 0
    ds.RescaleSlope = 1
    ds.RescaleIntercept = -1024
    ds.WindowCenter = 50
    ds.WindowWidth = 350
    ds.SecondaryCaptureDeviceManufacturer = "ONIS25"
    ds.PixelData = (np.zeros((rows, columns), dtype=np.uint16)).tobytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    ds.save_as(str(path), enforce_file_format=True, little_endian=True, implicit_vr=False)
    return path


@pytest.fixture
def synthetic_onis_sc_series(tmp_path: Path) -> Path:
    study = generate_uid()
    series = generate_uid()
    d = tmp_path / "sc_in"
    for idx, z in enumerate([-5.0, -2.5, 0.0, 2.5, 5.0], start=1):
        _make_onis_sc_slice(
            d / f"CT{idx:04d}.dcm",
            study_uid=study,
            series_uid=series,
            patient_id="ONIS01",
            patient_name="EXPORTED^PATIENT",
            rows=16,
            columns=16,
            pixel_spacing=(0.816, 0.816),
            iop=(1, 0, 0, 0, 1, 0),
            ipp=(-100.0, -100.0, z),
        )
    return d


@pytest.fixture
def synthetic_ct_series_with_localizer(tmp_path: Path, synthetic_ct_series: Path) -> Path:
    study = pydicom.dcmread(str(next(synthetic_ct_series.iterdir()))).StudyInstanceUID
    series = pydicom.dcmread(str(next(synthetic_ct_series.iterdir()))).SeriesInstanceUID
    forref = pydicom.dcmread(str(next(synthetic_ct_series.iterdir()))).FrameOfReferenceUID
    _make_ct_slice(
        synthetic_ct_series / "CT_LOC.dcm",
        study_uid=study,
        series_uid=series,
        frame_of_reference_uid=forref,
        patient_id="PHANTOM01",
        patient_name="TEST^PHANTOM",
        study_id="S001",
        instance_number=99,
        rows=16,
        columns=16,
        pixel_spacing=(1.0, 1.0),
        iop=(1, 0, 0, 0, 1, 0),
        ipp=(0.0, 0.0, -100.0),
        image_type=("ORIGINAL", "PRIMARY", "LOCALIZER"),
    )
    return synthetic_ct_series
