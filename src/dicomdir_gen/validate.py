"""Validação da série CT antes da geração do DICOMDIR.

Regras derivadas de:
- Pesquisa do usuário (módulo de File-set PS3.10, IOD CT).
- Apêndice 1 do Focal/Monaco 3.30 Conformance Statement
  (``Import Processing for DICOM CT, MR.txt`` no diretório).
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from .scan import CT_IMAGE_STORAGE_UID, InstanceInfo

log = logging.getLogger(__name__)

Severity = Literal["fatal", "warning"]

AXIAL_IOP = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
AXIAL_TOL = 1e-3            # tolerância por componente do IOP
IOP_MATCH_TOL = 1e-5        # tolerância de uniformidade do IOP entre fatias
PIXEL_SPACING_TOL = 1e-4    # mm
SPACING_UNIFORMITY_TOL = 0.01  # 1% da mediana


@dataclass
class ValidationIssue:
    code: str
    severity: Severity
    message: str
    instance_path: Path | None = None


@dataclass
class ValidationReport:
    issues: list[ValidationIssue] = field(default_factory=list)
    filtered: list[InstanceInfo] = field(default_factory=list)

    @property
    def fatal(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == "fatal"]

    @property
    def warnings(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == "warning"]

    def add(self, issue: ValidationIssue) -> None:
        self.issues.append(issue)


def _cross(a: tuple[float, ...], b: tuple[float, ...]) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm(v: tuple[float, ...]) -> float:
    return math.sqrt(sum(x * x for x in v))


def _unit(v: tuple[float, float, float]) -> tuple[float, float, float]:
    n = _norm(v)
    if n == 0:
        return (0.0, 0.0, 0.0)
    return (v[0] / n, v[1] / n, v[2] / n)


def _degrade(severity: Severity, strict: bool) -> Severity:
    return severity if strict else "warning"


MANDATORY_TAGS_DESC = {
    "patient_name": "PatientName (0010,0010)",
    "patient_id": "PatientID (0010,0020)",
    "study_id": "StudyID (0020,0010)",
    "bits_allocated": "BitsAllocated (0028,0100)",
    "bits_stored": "BitsStored (0028,0101)",
    "pixel_representation": "PixelRepresentation (0028,0103)",
    "rescale_slope": "RescaleSlope (0028,1053)",
    "rescale_intercept": "RescaleIntercept (0028,1052)",
    "image_type": "ImageType (0008,0008)",
}


def _check_mandatory_tags(report: ValidationReport, instances: list[InstanceInfo], strict: bool) -> None:
    for inst in instances:
        missing: list[str] = []
        for attr, desc in MANDATORY_TAGS_DESC.items():
            val = getattr(inst, attr)
            if val is None or (isinstance(val, (str, tuple, list)) and len(val) == 0):
                missing.append(desc)
        if missing:
            report.add(
                ValidationIssue(
                    code="E023",
                    severity=_degrade("fatal", strict),
                    message="Tags mandatórias do Apêndice 1 Monaco ausentes: " + ", ".join(missing),
                    instance_path=inst.path,
                )
            )


def validate_series(instances: list[InstanceInfo], strict: bool = True) -> ValidationReport:
    """Aplica todas as regras de validação.

    ``instances`` é a saída de :func:`scan.scan_directory`.
    ``strict`` controla se regras degradáveis (ver tabela no plano) são fatais
    (modo padrão) ou apenas warnings.

    Retorna ``ValidationReport`` com ``filtered`` contendo as instâncias que
    devem ser incluídas no DICOMDIR (já sem LOCALIZERs e duplicatas).
    """
    report = ValidationReport()

    if not instances:
        report.add(ValidationIssue("E001", "fatal", "Nenhuma instância DICOM legível no diretório."))
        return report

    # W014: remover LOCALIZER
    without_localizer: list[InstanceInfo] = []
    for inst in instances:
        it = tuple(x.upper() for x in inst.image_type)
        if "LOCALIZER" in it:
            report.add(ValidationIssue("W014", "warning", "Instância LOCALIZER ignorada.", inst.path))
            continue
        if "DERIVED" in it:
            report.add(ValidationIssue("W015", "warning", "Instância DERIVED aceita mas avisada.", inst.path))
        without_localizer.append(inst)

    if not without_localizer:
        report.add(ValidationIssue("E001", "fatal", "Nenhuma instância restante após remover localizers."))
        return report

    # W016: SOP Instance UID duplicado -> manter primeiro
    seen_uids: set[str] = set()
    deduped: list[InstanceInfo] = []
    for inst in without_localizer:
        if inst.sop_instance_uid and inst.sop_instance_uid in seen_uids:
            report.add(
                ValidationIssue(
                    "W016", "warning",
                    f"SOPInstanceUID duplicado ignorado: {inst.sop_instance_uid}",
                    inst.path,
                )
            )
            continue
        seen_uids.add(inst.sop_instance_uid)
        deduped.append(inst)

    # E005: SOP Class suportada (MVP = CT Image Storage)
    bad_sop = [i for i in deduped if i.sop_class_uid != CT_IMAGE_STORAGE_UID]
    if bad_sop:
        report.add(
            ValidationIssue(
                "E005", "fatal",
                f"{len(bad_sop)} instância(s) com SOP Class fora de CT Image Storage "
                f"({CT_IMAGE_STORAGE_UID}): {sorted({i.sop_class_uid for i in bad_sop})}",
            )
        )
        return report

    # E002–E004: unicidade de paciente/estudo/série
    patients = {i.patient_id for i in deduped if i.patient_id}
    studies = {i.study_instance_uid for i in deduped if i.study_instance_uid}
    series = {i.series_instance_uid for i in deduped if i.series_instance_uid}
    if len(patients) > 1:
        report.add(ValidationIssue("E002", "fatal", f"Múltiplos PatientID: {patients}"))
    if len(studies) > 1:
        report.add(ValidationIssue("E003", "fatal", f"Múltiplos StudyInstanceUID: {studies}"))
    if len(series) > 1:
        report.add(ValidationIssue("E004", "fatal", f"Múltiplos SeriesInstanceUID: {series}"))

    # E006: FrameOfReferenceUID
    frors = {i.frame_of_reference_uid for i in deduped}
    if None in frors or len(frors) > 1:
        report.add(
            ValidationIssue("E006", "fatal", f"FrameOfReferenceUID inconsistente ou ausente: {frors}")
        )

    # E007: Rows/Columns uniformes
    rows = {i.rows for i in deduped}
    cols = {i.columns for i in deduped}
    if len(rows) > 1 or None in rows:
        report.add(ValidationIssue("E007", "fatal", f"Rows divergentes: {rows}"))
    if len(cols) > 1 or None in cols:
        report.add(ValidationIssue("E007", "fatal", f"Columns divergentes: {cols}"))

    # E008: PixelSpacing uniforme
    ps_values = [i.pixel_spacing for i in deduped if i.pixel_spacing is not None]
    if len(ps_values) != len(deduped):
        report.add(ValidationIssue("E008", "fatal", "PixelSpacing ausente em pelo menos uma instância."))
    elif ps_values:
        ref = ps_values[0]
        for v in ps_values[1:]:
            if abs(v[0] - ref[0]) > PIXEL_SPACING_TOL or abs(v[1] - ref[1]) > PIXEL_SPACING_TOL:
                report.add(ValidationIssue("E008", "fatal", f"PixelSpacing divergente: {ref} vs {v}"))
                break

    # E009: IOP uniforme
    iops = [i.image_orientation_patient for i in deduped if i.image_orientation_patient is not None]
    if len(iops) != len(deduped):
        report.add(ValidationIssue("E009", "fatal", "ImageOrientationPatient ausente em pelo menos uma instância."))
    elif iops:
        ref = iops[0]
        for v in iops[1:]:
            if any(abs(a - b) > IOP_MATCH_TOL for a, b in zip(ref, v)):
                report.add(ValidationIssue("E009", "fatal", f"IOP divergente entre fatias: {ref} vs {v}"))
                break

    # E022: IOP axial (Monaco aceita apenas axial)
    if iops:
        ref = iops[0]
        if any(abs(a - b) > AXIAL_TOL for a, b in zip(ref, AXIAL_IOP)):
            report.add(
                ValidationIssue(
                    "E022", "fatal",
                    f"IOP não-axial (esperado {AXIAL_IOP}, obtido {ref}). Monaco rejeita.",
                )
            )

    # E010: Photometric MONOCHROME2
    for inst in deduped:
        if inst.photometric_interpretation and inst.photometric_interpretation.upper() != "MONOCHROME2":
            report.add(
                ValidationIssue(
                    "E010", _degrade("fatal", strict),
                    f"PhotometricInterpretation={inst.photometric_interpretation} (esperado MONOCHROME2)",
                    inst.path,
                )
            )

    # E011: IPP duplicado
    ipps = [i.image_position_patient for i in deduped]
    seen: dict[tuple[float, float, float], Path] = {}
    dup = False
    for inst, ipp in zip(deduped, ipps):
        if ipp is None:
            report.add(ValidationIssue("E011", "fatal", "ImagePositionPatient ausente.", inst.path))
            dup = True
            continue
        if ipp in seen:
            report.add(
                ValidationIssue(
                    "E011", "fatal",
                    f"ImagePositionPatient duplicado: {ipp} (outra instância em {seen[ipp]})",
                    inst.path,
                )
            )
            dup = True
        else:
            seen[ipp] = inst.path

    # E012/E013: monotonia e uniformidade ao longo da normal
    if not dup and iops and all(ipp is not None for ipp in ipps):
        ref_iop = iops[0]
        row_cos = tuple(ref_iop[:3])
        col_cos = tuple(ref_iop[3:])
        normal = _unit(_cross(row_cos, col_cos))
        projs = [
            sum(ipp[k] * normal[k] for k in range(3))
            for ipp in ipps if ipp is not None
        ]
        ordered = sorted(projs)
        if projs != ordered and projs != list(reversed(ordered)):
            report.add(
                ValidationIssue(
                    "E012", _degrade("fatal", strict),
                    "IPPs não estão monotonicamente ordenados ao longo da normal do plano.",
                )
            )
        if len(projs) >= 2:
            diffs = [abs(ordered[k + 1] - ordered[k]) for k in range(len(ordered) - 1)]
            median = sorted(diffs)[len(diffs) // 2]
            if median > 0 and any(abs(d - median) / median > SPACING_UNIFORMITY_TOL for d in diffs):
                report.add(
                    ValidationIssue(
                        "E013", _degrade("fatal", strict),
                        f"Espaçamento entre fatias não-uniforme (mediana {median:.3f} mm).",
                    )
                )

    # E018: InstanceNumber presente
    missing_in = [i for i in deduped if i.instance_number is None]
    if missing_in:
        report.add(
            ValidationIssue(
                "E018", _degrade("fatal", strict),
                f"{len(missing_in)} instância(s) sem InstanceNumber (ordenação usará IPP projetado).",
            )
        )

    # E023: Tags mandatórias do Apêndice 1
    _check_mandatory_tags(report, deduped, strict)

    report.filtered = deduped
    return report
