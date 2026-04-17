from __future__ import annotations

from pathlib import Path

from dicomdir_gen.reorg import is_ps310_component, plan_layout, sanitize_fileset_id
from dicomdir_gen.scan import scan_directory


def test_layout_produces_canonical_paths(synthetic_ct_series: Path):
    insts = scan_directory(synthetic_ct_series)
    mapping = plan_layout(insts)
    assert len(mapping) == 5
    for rel in mapping.values():
        parts = rel.parts
        assert parts[0] == "DICOM"
        assert parts[1] == "ST000000"
        assert parts[2] == "SE000000"
        assert parts[3].startswith("IM")
        assert all(is_ps310_component(p) for p in parts)


def test_layout_ordered_by_instance_number(synthetic_ct_series: Path):
    insts = sorted(scan_directory(synthetic_ct_series), key=lambda i: i.instance_number or 0)
    mapping = plan_layout(insts)
    # O mapping deve ordenar por InstanceNumber; IM00001 → menor InstanceNumber.
    rels = [str(mapping[i.path]) for i in insts]
    names = [r.rsplit("/", 1)[-1] for r in rels]
    assert names == sorted(names)


def test_sanitize_fileset_id():
    assert sanitize_fileset_id("CT_0222") == "CT_0222"
    assert sanitize_fileset_id("  CT Plano 1  ") == "__CT_PLANO_1__"
    assert sanitize_fileset_id("") == "DICOMDIR_CT"
    assert len(sanitize_fileset_id("X" * 30)) == 16


def test_is_ps310_component():
    assert is_ps310_component("IM00001")
    assert is_ps310_component("ST000000")
    assert not is_ps310_component("IM.DCM")
    assert not is_ps310_component("long_name_over_8")
    assert not is_ps310_component("lowercase")
