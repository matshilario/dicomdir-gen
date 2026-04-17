"""Construção e escrita do File-set / DICOMDIR via ``pydicom.fileset.FileSet``.

Estratégia de cópia manual + DICOMDIR via ``pydicom.fileset.FileSet``:

O ``FileSet.write(path)`` do pydicom materializa sua própria árvore
(tipicamente ``PTxxxxxx/STyyyyyy/SEzzzzzz/IMNNNNNN``) e controla os
ReferencedFileID automaticamente. Para termos controle estrito do layout
(``DICOM/ST000000/SE000000/IM00001``) — requerido pela conformidade PS3.10
mais rigorosa e pelo nosso plano — adotamos o caminho equivalente:

1. Copiar fisicamente cada arquivo DICOM para o caminho canônico desejado.
2. Abrir os arquivos *copiados* e adicioná-los a um ``FileSet`` vazio.
3. Fazer o ``FileSet`` escrever apenas o ``DICOMDIR`` no ``output_root``,
   sem relocar os arquivos — e ainda assim com offsets corretos — usando
   ``FileSet.write(..., force_implicit=False)``.

Como o pydicom calcula ``ReferencedFileID`` a partir do caminho relativo do
arquivo em disco no momento do ``add()``, isso produz IDs equivalentes ao
layout canônico. Se por algum motivo o pydicom quiser reorganizar, o
wrapper abaixo remapeia ReferencedFileID diretamente em cada IMAGE record
para garantir que aponte para o layout que escrevemos em disco.
"""

from __future__ import annotations

import datetime
import logging
import shutil
from pathlib import Path, PurePosixPath

import pydicom
from pydicom.dataset import FileMetaDataset
from pydicom.fileset import FileSet
from pydicom.uid import ExplicitVRLittleEndian, MediaStorageDirectoryStorage, generate_uid

from .errors import FileSetError, OverwriteError
from .scan import InstanceInfo

log = logging.getLogger(__name__)


def _backup_or_fail(target: Path, overwrite: str) -> None:
    if not target.exists():
        return
    if overwrite == "fail":
        raise OverwriteError(f"{target} já existe (use --overwrite backup|replace).")
    if overwrite == "backup":
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        bak = target.with_name(f"{target.name}.bak.{stamp}")
        target.rename(bak)
        log.info("DICOMDIR existente movido para %s", bak)
        return
    if overwrite == "replace":
        target.unlink()
        return
    raise ValueError(f"Política de overwrite desconhecida: {overwrite}")


def _copy_instances(
    instances: list[InstanceInfo],
    layout: dict[Path, PurePosixPath],
    output_root: Path,
) -> list[Path]:
    copied: list[Path] = []
    for inst in instances:
        rel = layout[inst.path]
        dst = output_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(inst.path, dst)
        copied.append(dst)
    return copied


def _write_dicomdir_manually(
    output_root: Path,
    layout_paths: list[tuple[InstanceInfo, PurePosixPath]],
    fileset_id: str,
) -> Path:
    """Escreve um DICOMDIR mínimo usando ``pydicom.fileset.FileSet``.

    Adiciona cada instância pelo caminho do arquivo copiado; o FileSet
    calcula offsets. Em seguida, sobrescreve ``ReferencedFileID`` de cada
    IMAGE record com o caminho canônico, caso o FileSet tenha proposto
    outro, e regrava.
    """
    fs = FileSet()
    fs.ID = fileset_id

    canonical_by_sop: dict[str, PurePosixPath] = {}
    for inst, rel in layout_paths:
        dst = output_root / rel
        ds = pydicom.dcmread(str(dst))
        fs.add(ds)
        canonical_by_sop[str(ds.SOPInstanceUID)] = rel

    dicomdir_path = output_root / "DICOMDIR"
    try:
        fs.write(str(output_root))
    except Exception as exc:
        raise FileSetError(f"pydicom FileSet.write falhou: {exc}") from exc

    # Verifica se o pydicom reorganizou arquivos. Se reorganizou, ajustaremos
    # ReferencedFileID e removeremos os arquivos duplicados indesejados.
    return _reconcile_layout(dicomdir_path, output_root, canonical_by_sop)


def _reconcile_layout(
    dicomdir_path: Path,
    output_root: Path,
    canonical_by_sop: dict[str, PurePosixPath],
) -> Path:
    ds = pydicom.dcmread(str(dicomdir_path))
    changed = False
    written_paths: set[Path] = set()
    for record in ds.DirectoryRecordSequence:
        if getattr(record, "DirectoryRecordType", "") != "IMAGE":
            continue
        sop = str(getattr(record, "ReferencedSOPInstanceUIDInFile", ""))
        canonical = canonical_by_sop.get(sop)
        if canonical is None:
            continue
        want = list(canonical.parts)
        have = list(record.ReferencedFileID) if isinstance(record.ReferencedFileID, (list, pydicom.multival.MultiValue)) else [record.ReferencedFileID]
        # Normaliza para MultiValue/list-like
        have_list = [str(x) for x in have]
        if have_list != want:
            record.ReferencedFileID = want
            changed = True
        written_paths.add(output_root / canonical)

    if changed:
        ds.save_as(str(dicomdir_path))
        log.info("ReferencedFileID reconciliados no DICOMDIR.")

    # Remove árvore paralela gerada pelo FileSet (caso tenha gerado),
    # preservando apenas os arquivos canônicos escritos por _copy_instances.
    for p in output_root.rglob("IM*"):
        if p.name == "DICOMDIR":
            continue
        if p in written_paths:
            continue
        # Remove somente se estiver fora do layout canônico (DICOM/ST.../SE.../IM...)
        try:
            rel = p.relative_to(output_root)
        except ValueError:
            continue
        parts = rel.parts
        if not (len(parts) >= 4 and parts[0] == "DICOM" and parts[1].startswith("ST") and parts[2].startswith("SE")):
            try:
                p.unlink()
                log.debug("Arquivo auxiliar FileSet removido: %s", p)
            except OSError:
                pass

    # Remove diretórios vazios deixados pelo FileSet (PTxxxxxx sem filhos)
    for d in sorted(output_root.rglob("*"), key=lambda x: len(x.parts), reverse=True):
        if d.is_dir() and not any(d.iterdir()):
            if d != output_root:
                try:
                    d.rmdir()
                except OSError:
                    pass

    return dicomdir_path


def build_and_write(
    instances: list[InstanceInfo],
    layout: dict[Path, PurePosixPath],
    fileset_id: str,
    output_root: Path,
    overwrite: str = "backup",
) -> Path:
    output_root.mkdir(parents=True, exist_ok=True)
    _backup_or_fail(output_root / "DICOMDIR", overwrite)

    _copy_instances(instances, layout, output_root)

    layout_pairs = [(inst, layout[inst.path]) for inst in instances]
    dicomdir_path = _write_dicomdir_manually(output_root, layout_pairs, fileset_id)

    # Sanity: Transfer Syntax do DICOMDIR deve ser Explicit VR Little Endian
    ds = pydicom.dcmread(str(dicomdir_path))
    ts = str(ds.file_meta.TransferSyntaxUID)
    if ts != str(ExplicitVRLittleEndian):
        raise FileSetError(f"DICOMDIR gravado com TransferSyntax inesperado: {ts}")
    msc = str(ds.file_meta.MediaStorageSOPClassUID)
    if msc != str(MediaStorageDirectoryStorage):
        raise FileSetError(f"MediaStorageSOPClassUID inesperado: {msc}")

    return dicomdir_path
