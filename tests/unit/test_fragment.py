from qstudio_nodes import Fragment


def test_validate_catches_problems() -> None:
    f = Fragment(2)
    f.g("h", 0).g("cx", 0, 0).g("rx", 1).g("nope", 0).g("h", 5)
    f.call("missing", [0, 1])
    errs = f.validate()
    assert any("repeated qubit" in e for e in errs)
    assert any("expects 1 params" in e for e in errs)
    assert any("unsupported gate" in e for e in errs)
    assert any("out of range" in e for e in errs)
    assert any("unknown subroutine" in e for e in errs)


def test_roundtrip_json() -> None:
    f = Fragment(2)
    f.subs["u"] = Fragment(2).g("cz", 0, 1)
    f.g("h", 0).call("u", [0, 1], inv=True).measure([0, 1], "c")
    assert Fragment.from_json(f.to_json()).to_json() == f.to_json()
    assert f.validate() == []
