"""Varredura recursiva e leitura mínima de instâncias DICOM."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import pydicom
from pydicom.errors import InvalidDicomError

log = logging.getLogger(__name__)

CT_IMAGE_STORAGE_UID = "1.2.840.10008.5.1.4.1.1.2"

IGNORE_SUFFIXES = {".dir", ".docx", ".txt", ".pdf", ".xml", ".md", ".log", ".ini"}
IGNORE_NAMES = {"DICOMDIR", "README", "LOCKFILE"}


@dataclass(frozen=True)
class InstanceInfo:
    path: Path
    sop_class_uid: str
    sop_instance_uid: str
    series_instance_uid: str
    study_instance_uid: str
    study_id: str | None
    patient_id: str
    patient_name: str
    frame_of_reference_uid: str | None
    image_position_patient: tuple[float, float, float] | None
    image_orientation_patient: tuple[float, float, float, float, float, float] | None
    rows: int | None
    columns: int | None
    pixel_spacing: tuple[float, float] | None
    photometric_interpretation: str | None
    image_type: tuple[str, ...]
    instance_number: int | None
    transfer_syntax_uid: str
    bits_allocated: int | None
    bits_stored: int | None
    pixel_representation: int | None
    rescale_slope: float | None
    rescale_intercept: float | None
    specific_character_set: str | None


def _to_tuple3(v) -> tuple[float, float, float] | None:
    if v is None:
        return None
    try:
        return (float(v[0]), float(v[1]), float(v[2]))
    except Exception:
        return None


def _to_tuple6(v) -> tuple[float, float, float, float, float, float] | None:
    if v is None:
        return None
    try:
        return tuple(float(x) for x in v)  # type: ignore[return-value]
    except Exception:
        return None


def _to_tuple2(v) -> tuple[float, float] | None:
    if v is None:
        return None
    try:
        return (float(v[0]), float(v[1]))
    except Exception:
        return None


def read_instance(path: Path) -> InstanceInfo | None:
    """Lê metadados mínimos de um arquivo DICOM.

    Retorna ``None`` se o arquivo não aparenta ser DICOM (sem preâmbulo / File Meta).
    Propaga exceção apenas em erros de I/O imprevisíveis.
    """
    try:
        ds = pydicom.dcmread(str(path), stop_before_pixels=True, force=False)
    except InvalidDicomError:
        log.debug("Não-DICOM ignorado: %s", path)
        return None
    except (OSError, PermissionError) as exc:
        log.warning("I/O falhou em %s: %s", path, exc)
        return None

    def g(tag, default=None):
        return getattr(ds, tag, default)

    it_raw = g("ImageType", None)
    if it_raw is None:
        image_type: list[str] = []
    else:
        try:
            image_type = [str(x) for x in it_raw]
        except TypeError:
            image_type = [str(it_raw)]

    ts_uid = ""
    if getattr(ds, "file_meta", None) is not None:
        ts_uid = str(getattr(ds.file_meta, "TransferSyntaxUID", "") or "")

    return InstanceInfo(
        path=path,
        sop_class_uid=str(g("SOPClassUID", "") or ""),
        sop_instance_uid=str(g("SOPInstanceUID", "") or ""),
        series_instance_uid=str(g("SeriesInstanceUID", "") or ""),
        study_instance_uid=str(g("StudyInstanceUID", "") or ""),
        study_id=str(g("StudyID")) if g("StudyID") is not None else None,
        patient_id=str(g("PatientID", "") or ""),
        patient_name=str(g("PatientName", "") or ""),
        frame_of_reference_uid=str(g("FrameOfReferenceUID")) if g("FrameOfReferenceUID") else None,
        image_position_patient=_to_tuple3(g("ImagePositionPatient")),
        image_orientation_patient=_to_tuple6(g("ImageOrientationPatient")),
        rows=int(g("Rows")) if g("Rows") is not None else None,
        columns=int(g("Columns")) if g("Columns") is not None else None,
        pixel_spacing=_to_tuple2(g("PixelSpacing")),
        photometric_interpretation=str(g("PhotometricInterpretation")) if g("PhotometricInterpretation") else None,
        image_type=tuple(str(x) for x in image_type),
        instance_number=int(g("InstanceNumber")) if g("InstanceNumber") is not None else None,
        transfer_syntax_uid=ts_uid,
        bits_allocated=int(g("BitsAllocated")) if g("BitsAllocated") is not None else None,
        bits_stored=int(g("BitsStored")) if g("BitsStored") is not None else None,
        pixel_representation=int(g("PixelRepresentation")) if g("PixelRepresentation") is not None else None,
        rescale_slope=float(g("RescaleSlope")) if g("RescaleSlope") is not None else None,
        rescale_intercept=float(g("RescaleIntercept")) if g("RescaleIntercept") is not None else None,
        specific_character_set=str(g("SpecificCharacterSet")) if g("SpecificCharacterSet") else None,
    )


def _should_skip(path: Path) -> bool:
    suffix = path.suffix.lower()
    if suffix in IGNORE_SUFFIXES:
        return True
    if path.name in IGNORE_NAMES:
        return True
    return False


def iter_candidate_files(root: Path) -> Iterable[Path]:
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        if _should_skip(p):
            continue
        yield p


def scan_directory(root: Path) -> list[InstanceInfo]:
    """Escaneia ``root`` recursivamente e retorna instâncias DICOM legíveis."""
    if not root.exists():
        from .errors import InputError

        raise InputError(f"Diretório de entrada não existe: {root}")
    if not root.is_dir():
        from .errors import InputError

        raise InputError(f"Caminho não é um diretório: {root}")

    instances: list[InstanceInfo] = []
    for path in iter_candidate_files(root):
        info = read_instance(path)
        if info is not None:
            instances.append(info)
    log.info("Scan concluído: %d instâncias DICOM em %s", len(instances), root)
    return instances
