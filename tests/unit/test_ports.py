from qstudio_nodes import EdgeClass, Kind, compat, compat_table


def test_counts_to_qreg_rejected_with_reason() -> None:
    c = compat(Kind.COUNTS, Kind.QREG)
    assert not c.ok
    assert c.reason is not None and "Counts is a measured classical result" in c.reason
    assert "StatePrep" in c.reason


def test_edge_classes() -> None:
    assert compat(Kind.QREG, Kind.QREG).edge_class is EdgeClass.COHERENT
    assert compat(Kind.UNITARY, Kind.ORACLE).edge_class is EdgeClass.SUBROUTINE
    assert compat(Kind.PARAMS, Kind.PARAMS).edge_class is EdgeClass.CLASSICAL
    assert compat(Kind.COUNTS, Kind.BITSTRINGS).edge_class is EdgeClass.CLASSICAL


def test_every_pair_has_a_verdict() -> None:
    table = compat_table()
    for src, row in table["matrix"].items():
        for dst, cell in row.items():
            assert cell["ok"] or cell["reason"], (src, dst)


def test_bridges_are_suggested() -> None:
    assert "BitstringsToOracle" in (compat(Kind.COUNTS, Kind.ORACLE).reason or "")
    assert "ClassifierToOracle" in (compat(Kind.PARAMS, Kind.ORACLE).reason or "")
    assert "Measure" in (compat(Kind.QREG, Kind.COUNTS).reason or "")
