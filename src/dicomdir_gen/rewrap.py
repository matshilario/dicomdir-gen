"""Detecção e conversão de série Secondary Capture → CT Image Storage.

Caso de uso: usuários exportam uma série CT do Onis (versão free) e o Onis
reencapsula como Secondary Capture (SOPClass `1.2.840.10008.5.1.4.1.1.7`),
apagando alguns metadados de geometria. O TPS (Monaco) recusa a importação.

Os arquivos exportados assim preservam:
- Rows, Columns, PixelSpacing, ImageOrientationPatient, ImagePositionPatient
- RescaleSlope/Intercept, Bits, PhotometricInterpretation
- PatientName, PatientID, WindowCenter/Width

E perdem (ou zeram):
- FrameOfReferenceUID — regeramos um único, compartilhado.
- SliceThickness — calculamos pela diferença entre IPPs ao longo da normal.
- SOPClassUID/Modality — regravamos como CT Image Storage / "CT".
- SeriesInstanceUID / SOPInstanceUID — novos UIDs (é uma nova série derivada).
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from pathlib import Path

import pydicom
from pydicom.dataset import FileMetaDataset
from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian, generate_uid

from .scan import CT_IMAGE_STORAGE_UID, InstanceInfo

log = logging.getLogger(__name__)

SECONDARY_CAPTURE_UID = "1.2.840.10008.5.1.4.1.1.7"
ONIS_MANUFACTURER_PREFIX = "ONIS"

REQUIRED_FOR_REWRAP = (
    "image_position_patient",
    "image_orientation_patient",
    "pixel_spacing",
    "rows",
    "columns",
    "bits_allocated",
    "bits_stored",
    "pixel_representation",
    "patient_name",
    "patient_id",
)


@dataclass
class RewrapDiagnosis:
    is_candidate: bool
    reason: str
    missing_fields: list[str]
    onis_detected: bool


def diagnose(instances: list[InstanceInfo]) -> RewrapDiagnosis:
    """Decide se uma série pode ser re-encapsulada como CT Image Storage."""
    if not instances:
        return RewrapDiagnosis(False, "série vazia", [], False)

    all_sc = all(i.sop_class_uid == SECONDARY_CAPTURE_UID for i in instances)
    if not all_sc:
        return RewrapDiagnosis(False, "instâncias não são todas Secondary Capture", [], False)

    onis = any(_has_onis_marker(i.path) for i in instances[:3])

    missing: list[str] = []
    first = instances[0]
    for attr in REQUIRED_FOR_REWRAP:
        if getattr(first, attr) in (None, "", ()):
            missing.append(attr)

    if missing:
        return RewrapDiagnosis(
            False,
            f"faltam campos críticos para reconstruir CT: {missing}",
            missing,
            onis,
        )

    return RewrapDiagnosis(True, "SC com geometria CT preservada", [], onis)


def _has_onis_marker(path: Path) -> bool:
    try:
        ds = pydicom.dcmread(str(path), stop_before_pixels=True, specific_tags=["SecondaryCaptureDeviceManufacturer"])
    except Exception:
        return False
    manuf = str(getattr(ds, "SecondaryCaptureDeviceManufacturer", "") or "")
    return manuf.upper().startswith(ONIS_MANUFACTURER_PREFIX)


def _slice_projection(ipp, iop) -> float:
    row = iop[:3]
    col = iop[3:]
    normal = (
        row[1] * col[2] - row[2] * col[1],
        row[2] * col[0] - row[0] * col[2],
        row[0] * col[1] - row[1] * col[0],
    )
    n = math.sqrt(sum(x * x for x in normal)) or 1.0
    return sum(ipp[k] * normal[k] / n for k in range(3))


def _infer_slice_thickness(instances: list[InstanceInfo]) -> float | None:
    valid = [i for i in instances if i.image_position_patient and i.image_orientation_patient]
    if len(valid) < 2:
        return None
    ref_iop = valid[0].image_orientation_patient
    projs = sorted(_slice_projection(i.image_position_patient, ref_iop) for i in valid)
    diffs = [abs(projs[k + 1] - projs[k]) for k in range(len(projs) - 1)]
    diffs = [d for d in diffs if d > 0]
    if not diffs:
        return None
    # Usa a mediana como espessura inferida (mm)
    diffs.sort()
    return diffs[len(diffs) // 2]


def rewrap_series(
    instances: list[InstanceInfo],
    output_dir: Path,
) -> list[Path]:
    """Gera uma nova série CT Image Storage a partir das instâncias SC.

    Retorna a lista de caminhos das instâncias CT geradas, prontas para
    passar por ``scan_directory`` novamente.
    """
    output_dir.mkdir(parents=True, exist_ok=True)

    frame_of_reference_uid = generate_uid()
    series_instance_uid = generate_uid()
    inferred_thickness = _infer_slice_thickness(instances)

    # Ordena por projeção do IPP na normal
    ref_iop = instances[0].image_orientation_patient
    ordered = sorted(
        instances,
        key=lambda i: _slice_projection(i.image_position_patient, ref_iop),
    )

    out_paths: list[Path] = []
    for idx, inst in enumerate(ordered, start=1):
        dst = output_dir / f"CT_{idx:05d}.dcm"
        _rewrap_one(
            src=inst.path,
            dst=dst,
            frame_of_reference_uid=frame_of_reference_uid,
            series_instance_uid=series_instance_uid,
            instance_number=idx,
            slice_thickness=inferred_thickness,
        )
        out_paths.append(dst)
    log.info("Rewrap SC→CT: %d instâncias geradas em %s", len(out_paths), output_dir)
    return out_paths


def _rewrap_one(
    src: Path,
    dst: Path,
    frame_of_reference_uid: str,
    series_instance_uid: str,
    instance_number: int,
    slice_thickness: float | None,
) -> None:
    ds = pydicom.dcmread(str(src))

    new_sop_instance_uid = generate_uid()

    file_meta = FileMetaDataset()
    file_meta.MediaStorageSOPClassUID = CTImageStorage
    file_meta.MediaStorageSOPInstanceUID = new_sop_instance_uid
    file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    file_meta.ImplementationClassUID = generate_uid()
    file_meta.ImplementationVersionName = "dicomdir_gen_0.1"
    ds.file_meta = file_meta

    # Identidade do objeto
    ds.SOPClassUID = CTImageStorage
    ds.SOPInstanceUID = new_sop_instance_uid
    ds.SeriesInstanceUID = series_instance_uid
    ds.FrameOfReferenceUID = frame_of_reference_uid
    ds.Modality = "CT"
    ds.InstanceNumber = instance_number
    if not getattr(ds, "SeriesNumber", None):
        ds.SeriesNumber = 1

    # ImageType: CT Image Module exige pelo menos DERIVED/PRIMARY/AXIAL
    ds.ImageType = ["DERIVED", "SECONDARY", "AXIAL"]

    # Propriedades CT-specific que o TPS espera. SliceThickness é a espessura
    # física de aquisição da fatia; SpacingBetweenSlices é a distância entre
    # centros de fatias consecutivas. Após um trim de Onis, ambas ficam iguais
    # à mediana do passo em Z (se o corte foi feito nas extremidades).
    if slice_thickness is not None:
        ds.SliceThickness = round(float(slice_thickness), 3)
        ds.SpacingBetweenSlices = round(float(slice_thickness), 3)
    # PositionReferenceIndicator opcional mas comum
    if "PositionReferenceIndicator" not in ds:
        ds.PositionReferenceIndicator = ""

    # Campos exigidos pelo conformance do Monaco / PS3.3 Basic Directory IOD /
    # criadores de record do pydicom. Garante presença E valor não-vazio.
    if not getattr(ds, "StudyID", None):
        ds.StudyID = "1"
    if not getattr(ds, "StudyDate", None):
        ds.StudyDate = "19700101"
    if not getattr(ds, "StudyTime", None):
        ds.StudyTime = "000000"
    if not hasattr(ds, "ReferringPhysicianName"):
        ds.ReferringPhysicianName = ""
    if not hasattr(ds, "AccessionNumber"):
        ds.AccessionNumber = ""
    if not hasattr(ds, "PatientBirthDate"):
        ds.PatientBirthDate = ""
    if not hasattr(ds, "PatientSex"):
        ds.PatientSex = ""
    # Manufacturer: preserve se vier do tomógrafo original; caso contrário,
    # sinaliza que o objeto foi reconstruído (não mente como se fosse um CT OEM).
    if not getattr(ds, "Manufacturer", None):
        ds.Manufacturer = "dicomdir_gen (rewrap)"
    if not getattr(ds, "ContentDate", None):
        ds.ContentDate = ds.StudyDate
    if not getattr(ds, "ContentTime", None):
        ds.ContentTime = ds.StudyTime

    # PatientPosition: crítico para TPS orientar o volume. Default HFS
    # (Head First Supine — posição dominante em radioterapia). O CLI loga
    # um aviso para o usuário confirmar manualmente se diferente.
    if not getattr(ds, "PatientPosition", None):
        ds.PatientPosition = "HFS"

    # AcquisitionNumber é comumente esperado por TPS
    if not getattr(ds, "AcquisitionNumber", None):
        ds.AcquisitionNumber = 1

    # Remove campos específicos de Secondary Capture que perdem sentido em CT.
    # Se o ManufacturerModelName aponta para a ferramenta de export (Onis),
    # limpa para não confundir o TPS.
    for tag_name in (
        "ConversionType",
        "SecondaryCaptureDeviceID",
        "SecondaryCaptureDeviceManufacturer",
        "SecondaryCaptureDeviceManufacturerModelName",
        "SecondaryCaptureDeviceSoftwareVersions",
        "DateOfSecondaryCapture",
        "TimeOfSecondaryCapture",
    ):
        if tag_name in ds:
            delattr(ds, tag_name)

    mmn = str(getattr(ds, "ManufacturerModelName", "") or "").upper()
    if mmn.startswith(ONIS_MANUFACTURER_PREFIX):
        ds.ManufacturerModelName = ""

    ds.save_as(str(dst), enforce_file_format=True, little_endian=True, implicit_vr=False)
