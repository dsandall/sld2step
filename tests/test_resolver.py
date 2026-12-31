"""Resolver: a part and an assembly with the same stem in one Pack and Go
both resolve, each to the kind of document the reference points at.  Uses
empty placeholder files only (no CAD).

    .venv/bin/python tests/test_resolver.py
"""
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import sldasm2step as S


def make(d: Path, names):
    for n in names:
        (d / n).parent.mkdir(parents=True, exist_ok=True)
        (d / n).write_bytes(b"")


def test_same_stem_part_and_assembly():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        make(d, ["X 1.0.SLDPRT", "X 1.0.SLDASM", "sub/Y.sldprt", "sub/Y.SLDASM"])
        r = S.Resolver([d])
        for name, doctype in (("X 1.0.SLDPRT", "PART"), ("X 1.0.SLDASM", "ASSEMBLY"),
                              ("Y.SLDPRT", "PART"), ("Y.SLDASM", "ASSEMBLY")):
            got = r.resolve(rf"C:\cad\{name}", doctype)
            assert got is not None, (name, doctype)
            assert got.suffix.upper() == Path(name).suffix.upper(), (name, got)


def test_pack_and_go_suffix_same_stem():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        make(d, ["X_123456.SLDPRT", "X_123456.SLDASM"])
        r = S.Resolver([d])
        assert r.resolve(r"C:\cad\X.SLDPRT", "PART").name == "X_123456.SLDPRT"
        assert r.resolve(r"C:\cad\X.SLDASM", "ASSEMBLY").name == "X_123456.SLDASM"


def test_wrong_kind_is_unresolved():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        make(d, ["X.SLDPRT"])
        r = S.Resolver([d])
        assert r.resolve(r"C:\cad\X.SLDASM", "ASSEMBLY") is None


def test_brackets_in_root_are_literal():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        make(d, ["Rev [A]/sub/X.sldprt", "Rev A/X.SLDPRT"])
        root = d / "Rev [A]"
        r = S.Resolver([root])
        assert r.resolve(r"C:\cad\X.SLDPRT", "PART") == root / "sub/X.sldprt"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
