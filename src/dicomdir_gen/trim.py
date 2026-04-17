"""Seleção interativa / não-interativa de fatias a preservar ou remover.

Fluxo de uso típico:
1. Usuário recebe uma tomografia com mais fatias do que o necessário.
2. `dicomdir-gen ... --trim` ordena as fatias pela coordenada Z (IPP)
   e mostra uma tabela numerada.
3. Usuário informa quais índices remover (ex.: "1-10,55-65") ou quais
   manter (ex.: "11-54").
4. A ferramenta filtra as instâncias e segue com o pipeline normal
   (rewrap, se for Onis SC; validação; DICOMDIR).
"""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .scan import InstanceInfo


@dataclass
class SliceView:
    index: int               # 1-based, ordem por IPP
    path: Path
    instance_number: int | None
    z_mm: float | None
    series_description: str | None = None


def _normal_from_iop(iop: tuple[float, ...]) -> tuple[float, float, float]:
    row = iop[:3]
    col = iop[3:]
    nx = row[1] * col[2] - row[2] * col[1]
    ny = row[2] * col[0] - row[0] * col[2]
    nz = row[0] * col[1] - row[1] * col[0]
    n = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
    return (nx / n, ny / n, nz / n)


def _z_projection(inst: InstanceInfo) -> float | None:
    if not inst.image_position_patient or not inst.image_orientation_patient:
        return None
    nx, ny, nz = _normal_from_iop(inst.image_orientation_patient)
    ipp = inst.image_position_patient
    return ipp[0] * nx + ipp[1] * ny + ipp[2] * nz


def list_slices(instances: list[InstanceInfo], descriptions: dict[Path, str] | None = None) -> list[SliceView]:
    """Retorna visões ordenadas por projeção do IPP na normal.

    ``descriptions`` permite injetar SeriesDescription lido fora (o InstanceInfo
    não carrega esse campo porque não é usado pela validação).
    """
    pairs = [(inst, _z_projection(inst)) for inst in instances]
    pairs.sort(key=lambda t: (t[1] is None, t[1] if t[1] is not None else 0.0))
    views: list[SliceView] = []
    for idx, (inst, z) in enumerate(pairs, start=1):
        views.append(
            SliceView(
                index=idx,
                path=inst.path,
                instance_number=inst.instance_number,
                z_mm=z,
                series_description=(descriptions or {}).get(inst.path),
            )
        )
    return views


def parse_index_spec(spec: str, max_index: int) -> set[int]:
    """Converte "1-5,10,15-20" em conjunto {1,2,3,4,5,10,15,16,17,18,19,20}.

    Todos os índices são 1-based. Levanta ``ValueError`` se malformado ou
    fora do intervalo.
    """
    if not spec or not spec.strip():
        return set()
    out: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            try:
                lo = int(a)
                hi = int(b)
            except ValueError as exc:
                raise ValueError(f"Intervalo inválido: {part!r}") from exc
            if lo > hi:
                lo, hi = hi, lo
            if lo < 1 or hi > max_index:
                raise ValueError(f"Intervalo {part} fora de 1..{max_index}")
            out.update(range(lo, hi + 1))
        else:
            try:
                i = int(part)
            except ValueError as exc:
                raise ValueError(f"Índice inválido: {part!r}") from exc
            if i < 1 or i > max_index:
                raise ValueError(f"Índice {i} fora de 1..{max_index}")
            out.add(i)
    return out


def render_table(views: list[SliceView]) -> str:
    """Formata uma tabela textual das fatias."""
    lines = [f"{'#':>4}  {'Arquivo':20s}  {'InstNum':>8s}  {'Z (mm)':>9s}  Descrição"]
    lines.append("-" * 70)
    for v in views:
        z = f"{v.z_mm:+.2f}" if v.z_mm is not None else "—"
        ino = str(v.instance_number) if v.instance_number is not None else "—"
        desc = v.series_description or ""
        fname = v.path.name[:20]
        lines.append(f"{v.index:>4}  {fname:20s}  {ino:>8s}  {z:>9s}  {desc}")
    return "\n".join(lines)


def apply_trim(
    instances: list[InstanceInfo],
    keep_indices: set[int],
    views: list[SliceView],
) -> list[InstanceInfo]:
    """Retorna apenas as instâncias cujos índices estão em ``keep_indices``.

    ``views`` traz o mapeamento índice → Path (mesma ordenação usada pelo CLI).
    """
    keep_paths = {v.path for v in views if v.index in keep_indices}
    return [i for i in instances if i.path in keep_paths]


def interactive_select(views: list[SliceView], stdin=sys.stdin, stderr=sys.stderr) -> set[int]:
    """Pergunta ao usuário quais manter/remover. Retorna índices a manter."""
    print(render_table(views), file=stderr)
    print(file=stderr)
    print("Digite os índices a REMOVER (ex.: '1-10,55-65'), ou nada para manter tudo.", file=stderr)
    print("Alternativa: prefixe com 'k ' para informar apenas os que deseja MANTER", file=stderr)
    print("             (ex.: 'k 11-54').", file=stderr)
    resp = stdin.readline().strip() if hasattr(stdin, "readline") else input()
    n = len(views)
    all_idx = set(range(1, n + 1))
    if not resp:
        return all_idx
    if resp.lower().startswith("k "):
        keep = parse_index_spec(resp[2:], n)
        if not keep:
            raise ValueError("Nenhum índice informado em 'k ...'.")
        return keep
    remove = parse_index_spec(resp, n)
    return all_idx - remove


def uniformity_report(instances: list[InstanceInfo], iop: tuple[float, ...]) -> dict:
    """Computa um resumo do espaçamento após trim, para alertar o usuário."""
    zs = sorted(
        (inst.image_position_patient[0] * _normal_from_iop(iop)[0]
         + inst.image_position_patient[1] * _normal_from_iop(iop)[1]
         + inst.image_position_patient[2] * _normal_from_iop(iop)[2])
        for inst in instances
        if inst.image_position_patient
    )
    if len(zs) < 2:
        return {"uniform": True, "n": len(zs), "spacings": []}
    diffs = [round(zs[i + 1] - zs[i], 4) for i in range(len(zs) - 1)]
    unique = sorted(set(diffs))
    return {"uniform": len(unique) == 1, "n": len(zs), "min": min(diffs), "max": max(diffs), "distinct": unique}
