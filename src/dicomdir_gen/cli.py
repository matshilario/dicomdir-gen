"""Entrypoint CLI do dicomdir_gen."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from . import __version__
from .errors import DicomDirGenError, OverwriteError
from .fileset import build_and_write
from .logging_setup import setup_logging
from .report import print_summary
from .reorg import plan_layout, sanitize_fileset_id
from .filtering import classify as classify_sop
from .rewrap import diagnose as diagnose_rewrap
from .rewrap import rewrap_series
from .scan import scan_directory
from .trim import (
    apply_trim,
    interactive_select,
    list_slices,
    parse_index_spec,
    render_table,
    uniformity_report,
)
from .validate import validate_series

log = logging.getLogger(__name__)


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="dicomdir-gen",
        description=(
            "Gera um arquivo DICOMDIR padrão PS3.10 a partir de um diretório "
            "com uma série CT DICOM solta, pronto para importação em TPS "
            "(ex.: Monaco/Elekta)."
        ),
    )
    p.add_argument("--input", "-i", required=True, type=Path, help="Diretório com os arquivos DICOM.")
    p.add_argument("--output", "-o", type=Path, default=None,
                   help="Diretório de saída (default: <input>_dicomdir).")
    p.add_argument("--fileset-id", default=None,
                   help="FileSetID a gravar no DICOMDIR (default: DICOMDIR_CT).")

    strictness = p.add_mutually_exclusive_group()
    strictness.add_argument("--strict", action="store_true", default=True,
                            help="(Default) Trata regras degradáveis como fatais.")
    strictness.add_argument("--lenient", dest="strict", action="store_false",
                            help="Permite alguns problemas como apenas avisos (ver README).")

    p.add_argument("--overwrite", choices=["fail", "backup", "replace"], default="backup",
                   help="O que fazer se já existir um DICOMDIR no diretório de saída.")
    p.add_argument("--rewrap", choices=["ask", "auto", "never"], default="ask",
                   help="Como agir se detectar Secondary Capture (ex.: export do Onis free): "
                        "'ask' pergunta no terminal (default), 'auto' reconstrói sem perguntar, "
                        "'never' apenas falha.")
    p.add_argument("--trim", action="store_true",
                   help="Entra em modo de seleção de fatias antes de validar "
                        "(descartar fatias fora da região de interesse).")
    p.add_argument("--trim-remove", default=None, metavar="SPEC",
                   help="Lista de índices a remover em modo não-interativo, "
                        "ex.: '1-10,55-65'. Implica --trim.")
    p.add_argument("--trim-keep", default=None, metavar="SPEC",
                   help="Lista de índices a manter em modo não-interativo, "
                        "ex.: '11-54'. Implica --trim.")
    p.add_argument("--list-slices", action="store_true",
                   help="Lista as fatias encontradas (ordenadas por Z) e sai.")
    p.add_argument("--dry-run", action="store_true",
                   help="Escaneia e valida, mas não escreve nada em disco.")
    p.add_argument("--log-level", default="INFO",
                   choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    p.add_argument("--log-json", type=Path, default=None,
                   help="Caminho para log estruturado em JSON lines.")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def run(args: argparse.Namespace) -> int:
    setup_logging(args.log_level, args.log_json)
    input_dir: Path = args.input.resolve()
    output_dir: Path = (args.output or input_dir.parent / (input_dir.name + "_dicomdir")).resolve()

    try:
        scanned = scan_directory(input_dir)
    except DicomDirGenError as exc:
        log.error("%s", exc)
        print(f"ERRO: {exc}", file=sys.stderr)
        return 2

    descriptions = _read_series_descriptions(scanned)

    if args.list_slices:
        views = list_slices(scanned, descriptions)
        print(render_table(views))
        return 0

    classification = classify_sop(scanned)
    if classification.is_mixed or classification.dropped:
        print("Classificação por SOP Class:", file=sys.stderr)
        for line in classification.summary_lines():
            print(f"  • {line}", file=sys.stderr)
    kept = classification.kept_ct + classification.kept_sc
    if not kept:
        print("ERRO: nenhum arquivo CT Image Storage ou Secondary Capture "
              "encontrado na pasta.", file=sys.stderr)
        return 2
    scanned = kept

    if args.trim or args.trim_remove or args.trim_keep:
        scanned = _apply_trim_flow(scanned, args, descriptions)
        if not scanned:
            print("ERRO: nenhuma fatia restante após o trim.", file=sys.stderr)
            return 2

    try:
        report = validate_series(scanned, strict=args.strict)
    except DicomDirGenError as exc:
        log.error("%s", exc)
        print(f"ERRO: {exc}", file=sys.stderr)
        return 2

    if report.fatal and _is_sc_rejection(report):
        diag = diagnose_rewrap(scanned)
        if diag.is_candidate and args.rewrap != "never":
            if args.rewrap == "auto" or _confirm_rewrap(diag):
                rewrap_dir = output_dir / "CT_rewrapped"
                print(f"\nReconstruindo série como CT Image Storage em {rewrap_dir}...\n", file=sys.stderr)
                rewrap_series(scanned, rewrap_dir)
                scanned = scan_directory(rewrap_dir)
                report = validate_series(scanned, strict=args.strict)
                input_dir = rewrap_dir

    fileset_id_raw = args.fileset_id
    if fileset_id_raw is None and report.filtered:
        series_uid = report.filtered[0].series_instance_uid
        suffix = series_uid.rsplit(".", 1)[-1][-4:] if series_uid else ""
        fileset_id_raw = f"CT_{suffix}" if suffix else "DICOMDIR_CT"
    elif fileset_id_raw is None:
        fileset_id_raw = "DICOMDIR_CT"
    fileset_id = sanitize_fileset_id(fileset_id_raw)

    dicomdir_path = None

    if report.fatal:
        print_summary(input_dir, output_dir, fileset_id, scanned, report, None, args.dry_run)
        return 2

    if args.dry_run:
        print_summary(input_dir, output_dir, fileset_id, scanned, report, None, True)
        return 0

    try:
        layout = plan_layout(report.filtered)
        dicomdir_path = build_and_write(
            instances=report.filtered,
            layout=layout,
            fileset_id=fileset_id,
            output_root=output_dir,
            overwrite=args.overwrite,
        )
    except OverwriteError as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 3
    except DicomDirGenError as exc:
        log.exception("Falha ao gerar DICOMDIR")
        print(f"ERRO: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        log.exception("Erro de I/O")
        print(f"ERRO de I/O: {exc}", file=sys.stderr)
        return 1

    print_summary(input_dir, output_dir, fileset_id, scanned, report, dicomdir_path, False)
    return 0


def _read_series_descriptions(scanned) -> dict:
    import pydicom

    out: dict = {}
    for inst in scanned[:max(3, len(scanned))]:
        try:
            ds = pydicom.dcmread(str(inst.path), stop_before_pixels=True,
                                 specific_tags=["SeriesDescription"])
            out[inst.path] = str(getattr(ds, "SeriesDescription", "") or "")
        except Exception:
            out[inst.path] = ""
    return out


def _apply_trim_flow(scanned, args, descriptions):
    views = list_slices(scanned, descriptions)
    n = len(views)

    if args.trim_keep:
        keep = parse_index_spec(args.trim_keep, n)
    elif args.trim_remove:
        keep = set(range(1, n + 1)) - parse_index_spec(args.trim_remove, n)
    else:
        keep = interactive_select(views)

    removed = n - len(keep)
    print(f"Trim: mantendo {len(keep)} de {n} fatias (removendo {removed}).",
          file=sys.stderr)

    trimmed = apply_trim(scanned, keep, views)
    if trimmed and trimmed[0].image_orientation_patient:
        info = uniformity_report(trimmed, trimmed[0].image_orientation_patient)
        if not info.get("uniform", True):
            print(
                f"AVISO: após o trim o espaçamento entre fatias não é uniforme "
                f"(min={info['min']}, max={info['max']}, distintos={info['distinct']}). "
                f"Se cortou fatias do meio, o TPS pode recusar a série.",
                file=sys.stderr,
            )
    return trimmed


def _is_sc_rejection(report) -> bool:
    return any(
        issue.code == "E005" and "1.2.840.10008.5.1.4.1.1.7" in issue.message
        for issue in report.fatal
    )


def _confirm_rewrap(diag) -> bool:
    print("", file=sys.stderr)
    print("=" * 60, file=sys.stderr)
    print("Não-conformidade detectada: série é Secondary Capture, não CT.", file=sys.stderr)
    if diag.onis_detected:
        print("Origem identificada: export do Onis (versão free degrada CT → SC).", file=sys.stderr)
    print("A geometria (IPP/IOP/PixelSpacing) está preservada, então é", file=sys.stderr)
    print("possível reconstruir como CT Image Storage com:", file=sys.stderr)
    print("  • novo FrameOfReferenceUID (compartilhado entre fatias);", file=sys.stderr)
    print("  • SliceThickness inferido pelo espaçamento em Z;", file=sys.stderr)
    print("  • novos SOPInstanceUID/SeriesInstanceUID (nova série derivada);", file=sys.stderr)
    print("  • SOPClassUID → CT Image Storage, Modality → CT.", file=sys.stderr)
    print("O TPS (Monaco) aceitará essa nova série para planejamento.", file=sys.stderr)
    print("=" * 60, file=sys.stderr)
    if not sys.stdin.isatty():
        print("stdin não é TTY: use --rewrap auto para rodar não-interativamente.", file=sys.stderr)
        return False
    ans = input("Deseja reconstruir agora? [s/N] ").strip().lower()
    return ans in ("s", "sim", "y", "yes")


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
