"""Classifica instâncias DICOM por SOP Class.

Quando o usuário aponta para uma pasta misturada (pasta raiz de um estudo
completo com CT + MR + RT Dose + Structured Reports + Secondary Captures
do Onis…), o pipeline não pode processar tudo. Aqui separamos:

- **kept_ct**   → CT Image Storage (útil direto).
- **kept_sc**   → Secondary Capture (candidato a rewrap → CT).
- **dropped**   → tudo o mais (MR, RT Plan/Dose, SR, US…) — ignorado.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from .scan import CT_IMAGE_STORAGE_UID, InstanceInfo

SECONDARY_CAPTURE_UID = "1.2.840.10008.5.1.4.1.1.7"

# Nomes humanos para SOP Classes comuns fora de CT/SC. A lista vem do padrão
# DICOM PS3.6 e de casos que já apareceram em pastas de paciente.
SOP_CLASS_NAMES: dict[str, str] = {
    "1.2.840.10008.5.1.4.1.1.1":      "Computed Radiography",
    "1.2.840.10008.5.1.4.1.1.2":      "CT Image",
    "1.2.840.10008.5.1.4.1.1.2.1":    "Enhanced CT Image",
    "1.2.840.10008.5.1.4.1.1.3.1":    "Ultrasound Multi-frame",
    "1.2.840.10008.5.1.4.1.1.4":      "MR Image",
    "1.2.840.10008.5.1.4.1.1.4.1":    "Enhanced MR Image",
    "1.2.840.10008.5.1.4.1.1.6.1":    "Ultrasound Image",
    "1.2.840.10008.5.1.4.1.1.7":      "Secondary Capture",
    "1.2.840.10008.5.1.4.1.1.9.1.1":  "12-lead ECG Waveform",
    "1.2.840.10008.5.1.4.1.1.11.1":   "Grayscale Softcopy Presentation State",
    "1.2.840.10008.5.1.4.1.1.66":     "Raw Data",
    "1.2.840.10008.5.1.4.1.1.66.4":   "Segmentation",
    "1.2.840.10008.5.1.4.1.1.88.11":  "Basic Text SR",
    "1.2.840.10008.5.1.4.1.1.88.22":  "Enhanced SR",
    "1.2.840.10008.5.1.4.1.1.88.33":  "Comprehensive SR",
    "1.2.840.10008.5.1.4.1.1.128":    "PET Image",
    "1.2.840.10008.5.1.4.1.1.481.1":  "RT Image",
    "1.2.840.10008.5.1.4.1.1.481.2":  "RT Dose",
    "1.2.840.10008.5.1.4.1.1.481.3":  "RT Structure Set",
    "1.2.840.10008.5.1.4.1.1.481.5":  "RT Plan",
    "1.2.840.10008.5.1.4.1.1.481.9":  "RT Ion Plan",
    "1.2.840.10008.5.1.4.39.1":       "Key Object Selection",
}


def name_for(uid: str) -> str:
    if not uid:
        return "(sem SOPClassUID)"
    return SOP_CLASS_NAMES.get(uid, uid)


@dataclass
class SOPClassification:
    kept_ct: list[InstanceInfo] = field(default_factory=list)
    kept_sc: list[InstanceInfo] = field(default_factory=list)
    dropped: dict[str, list[InstanceInfo]] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return len(self.kept_ct) + len(self.kept_sc) + sum(len(v) for v in self.dropped.values())

    @property
    def total_dropped(self) -> int:
        return sum(len(v) for v in self.dropped.values())

    @property
    def is_mixed(self) -> bool:
        kinds = 0
        if self.kept_ct:
            kinds += 1
        if self.kept_sc:
            kinds += 1
        if self.dropped:
            kinds += 1
        return kinds > 1

    def summary_lines(self) -> list[str]:
        out: list[str] = []
        if self.kept_ct:
            out.append(f"{len(self.kept_ct)} CT Image Storage (usáveis direto)")
        if self.kept_sc:
            out.append(f"{len(self.kept_sc)} Secondary Capture (conversíveis para CT)")
        for uid, lst in sorted(self.dropped.items(), key=lambda kv: -len(kv[1])):
            out.append(f"{len(lst)} {name_for(uid)} [{uid or '—'}] — ignorados")
        return out


def classify(instances: Iterable[InstanceInfo]) -> SOPClassification:
    report = SOPClassification()
    for inst in instances:
        uid = inst.sop_class_uid or ""
        if uid == CT_IMAGE_STORAGE_UID:
            report.kept_ct.append(inst)
        elif uid == SECONDARY_CAPTURE_UID:
            report.kept_sc.append(inst)
        else:
            report.dropped.setdefault(uid, []).append(inst)
    return report
