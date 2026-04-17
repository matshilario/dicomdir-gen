"""Hierarquia de exceções do dicomdir_gen."""

from __future__ import annotations


class DicomDirGenError(Exception):
    """Raiz de todas as exceções do pacote."""


class InputError(DicomDirGenError):
    """Diretório de entrada inválido, vazio ou inacessível."""


class UnsupportedSOPClassError(DicomDirGenError):
    """SOP Class encontrada mas fora do conjunto suportado (MVP = CT Image Storage)."""


class ValidationError(DicomDirGenError):
    """Erro de validação da série (consolida issues fatais)."""


class FileSetError(DicomDirGenError):
    """Falha interna durante a construção ou escrita do File-set / DICOMDIR."""


class OverwriteError(DicomDirGenError):
    """DICOMDIR pré-existente conflita com política de sobrescrita."""
