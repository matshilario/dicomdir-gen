"""Relatório final em pt-BR para o usuário."""

from __future__ import annotations

from pathlib import Path

from .scan import InstanceInfo
from .validate import ValidationReport


def _unique(vals):
    return {v for v in vals if v is not None}


def print_summary(
    input_dir: Path,
    output_dir: Path,
    fileset_id: str,
    scanned: list[InstanceInfo],
    report: ValidationReport,
    dicomdir_path: Path | None,
    dry_run: bool,
) -> None:
    accepted = report.filtered
    skipped = len(scanned) - len(accepted)

    print("=" * 60)
    print("Relatório de geração DICOMDIR")
    print("=" * 60)
    print(f"Entrada:      {input_dir}")
    print(f"Saída:        {output_dir}")
    print(f"FileSet ID:   {fileset_id}")
    print()
    print(f"Instâncias encontradas:  {len(scanned)}")
    print(f"Instâncias aceitas:      {len(accepted)}")
    print(f"Instâncias ignoradas:    {skipped}")

    if accepted:
        patients = _unique(i.patient_name for i in accepted)
        pids = _unique(i.patient_id for i in accepted)
        studies = _unique(i.study_instance_uid for i in accepted)
        series = _unique(i.series_instance_uid for i in accepted)
        print()
        print(f"Paciente: {', '.join(sorted(patients))}  (ID: {', '.join(sorted(pids))})")
        print(f"Study UID:  {', '.join(sorted(studies))}")
        print(f"Series UID: {', '.join(sorted(series))}")
        print(f"Modalidade: CT   Fatias: {len(accepted)}")

    print()
    print(f"Validação: {len(report.fatal)} fatal(is), {len(report.warnings)} aviso(s)")
    for issue in report.issues:
        loc = f" @ {issue.instance_path.name}" if issue.instance_path else ""
        print(f"  [{issue.severity.upper():7}] {issue.code}: {issue.message}{loc}")

    print()
    if dry_run:
        print("Modo --dry-run: nada foi escrito em disco.")
    elif dicomdir_path is None:
        print("DICOMDIR NÃO foi gerado (validação falhou).")
    else:
        size = dicomdir_path.stat().st_size
        print(f"DICOMDIR gerado: {dicomdir_path}  ({size} bytes)")
    print("=" * 60)
