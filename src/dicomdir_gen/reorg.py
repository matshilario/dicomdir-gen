"""Mapeamento de arquivos originais para layout canônico PS3.10.

Regras:
- Componentes ``[A-Z0-9_]`` com até 8 chars, até 8 componentes.
- Sem extensão (`IM00001` em vez de `IM00001.DCM`) para conformidade estrita.
- Um paciente / um estudo / uma série no MVP → `DICOM/ST000000/SE000000/IMxxxxx`.
"""

from __future__ import annotations

import math
from pathlib import Path, PurePosixPath

from .scan import InstanceInfo


def _slice_sort_key(inst: InstanceInfo) -> tuple[int, float]:
    if inst.instance_number is not None:
        return (0, float(inst.instance_number))
    ipp = inst.image_position_patient
    iop = inst.image_orientation_patient
    if ipp is not None and iop is not None:
        row = iop[:3]
        col = iop[3:]
        normal = (
            row[1] * col[2] - row[2] * col[1],
            row[2] * col[0] - row[0] * col[2],
            row[0] * col[1] - row[1] * col[0],
        )
        n = math.sqrt(sum(x * x for x in normal)) or 1.0
        proj = sum(ipp[k] * normal[k] / n for k in range(3))
        return (1, proj)
    return (2, 0.0)


def _image_filename(index: int, total: int) -> str:
    if total <= 10**5:
        return f"IM{index:05d}"
    if total <= 10**6:
        return f"IM{index:06d}"
    raise ValueError(f"Muitas instâncias para nome de 8 chars: {total}")


def plan_layout(
    instances: list[InstanceInfo],
    study_dir: str = "ST000000",
    series_dir: str = "SE000000",
) -> dict[Path, PurePosixPath]:
    """Mapeia ``inst.path`` → caminho relativo dentro do File-set."""
    ordered = sorted(instances, key=_slice_sort_key)
    n = len(ordered)
    mapping: dict[Path, PurePosixPath] = {}
    for idx, inst in enumerate(ordered, start=1):
        name = _image_filename(idx, n)
        mapping[inst.path] = PurePosixPath("DICOM") / study_dir / series_dir / name
    return mapping


_VALID_CHARS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")


def is_ps310_component(s: str) -> bool:
    return 1 <= len(s) <= 8 and set(s).issubset(_VALID_CHARS)


def sanitize_fileset_id(proposed: str, default: str = "DICOMDIR_CT") -> str:
    up = "".join(c if c.upper() in _VALID_CHARS else "_" for c in proposed.upper())
    if not up:
        up = default
    return up[:16]
