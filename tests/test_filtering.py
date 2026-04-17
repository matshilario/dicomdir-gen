from __future__ import annotations

from dataclasses import replace

from dicomdir_gen.filtering import (
    CT_IMAGE_STORAGE_UID,
    SECONDARY_CAPTURE_UID,
    classify,
    name_for,
)
from dicomdir_gen.scan import scan_directory


def test_classify_pure_ct(synthetic_ct_series):
    insts = scan_directory(synthetic_ct_series)
    cls = classify(insts)
    assert len(cls.kept_ct) == 5
    assert cls.kept_sc == []
    assert cls.dropped == {}
    assert not cls.is_mixed


def test_classify_pure_sc(synthetic_onis_sc_series):
    insts = scan_directory(synthetic_onis_sc_series)
    cls = classify(insts)
    assert cls.kept_ct == []
    assert len(cls.kept_sc) == 5
    assert cls.dropped == {}


def test_classify_mixed(synthetic_ct_series, synthetic_onis_sc_series):
    insts = scan_directory(synthetic_ct_series) + scan_directory(synthetic_onis_sc_series)
    fake_mr = replace(insts[0], sop_class_uid="1.2.840.10008.5.1.4.1.1.4")
    fake_rt = replace(insts[0], sop_class_uid="1.2.840.10008.5.1.4.1.1.481.5")
    cls = classify(insts + [fake_mr, fake_rt])
    assert cls.is_mixed
    assert "1.2.840.10008.5.1.4.1.1.4" in cls.dropped
    assert "1.2.840.10008.5.1.4.1.1.481.5" in cls.dropped
    assert cls.total_dropped == 2


def test_name_for_known():
    assert name_for(CT_IMAGE_STORAGE_UID) == "CT Image"
    assert name_for(SECONDARY_CAPTURE_UID) == "Secondary Capture"
    assert name_for("1.2.840.10008.5.1.4.1.1.481.2") == "RT Dose"


def test_name_for_unknown():
    assert name_for("1.2.3.4.5.unknown") == "1.2.3.4.5.unknown"
    assert name_for("") == "(sem SOPClassUID)"


def test_summary_lines_contains_human_names(synthetic_ct_series):
    insts = scan_directory(synthetic_ct_series)
    fake_rt = replace(insts[0], sop_class_uid="1.2.840.10008.5.1.4.1.1.481.5")
    cls = classify(insts + [fake_rt])
    joined = "\n".join(cls.summary_lines())
    assert "CT Image Storage" in joined
    assert "RT Plan" in joined
