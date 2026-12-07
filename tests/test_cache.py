"""--cache must never hand one part another part's body.

Two different public sample parts are copied under names that differ only
after a dot ("PART 1.00.SLDPRT" and "PART 1.00-2.SLDPRT"); both are converted
through one cache folder, cold and then warm, and each must keep its own
volume.  Needs the public test set (samples/fetch.sh).

    .venv/bin/python tests/test_cache.py
"""
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

from OCP.GProp import GProp_GProps
from OCP.BRepGProp import BRepGProp
import sldasm2step as S

PARTS = HERE / "samples" / "parts"


def volume(shape):
    g = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, g)
    return g.Mass()


def volumes(files, cache):
    b = S.AssemblyBuilder(S.Resolver([]), S.AsmReport("t"), cache=cache)
    return [volume(b.st.GetShape_s(b.part_label(f))) for f in files]


def test_dotted_names_do_not_share_an_entry():
    src = [PARTS / "C00_cube_10mm.SLDPRT", PARTS / "C04_cube_hole_5mm.SLDPRT"]
    if not all(p.exists() for p in src):
        print("SKIP: run samples/fetch.sh first")
        return
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        files = [d / "PART 1.00.SLDPRT", d / "PART 1.00-2.SLDPRT"]
        for s, f in zip(src, files):
            shutil.copy(s, f)
        truth = volumes(files, None)
        assert abs(truth[0] - truth[1]) > 1.0, truth
        cache = d / "cache"
        cold = volumes(files, cache)
        warm = volumes(files, cache)
        for got, want in ((cold, truth), (warm, truth)):
            assert all(abs(g - w) < 1e-6 * max(1.0, w) for g, w in zip(got, want)), (got, want)
        assert len(list(cache.glob("*.brep"))) == 2, sorted(p.name for p in cache.iterdir())


def test_entry_with_another_key_is_ignored():
    src = PARTS / "C00_cube_10mm.SLDPRT"
    if not src.exists():
        print("SKIP: run samples/fetch.sh first")
        return
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        f = d / "P.SLDPRT"
        shutil.copy(src, f)
        cache = d / "cache"
        volumes([f], cache)
        meta = next(cache.glob("*.json"))
        meta.write_text(meta.read_text().replace('"key": "', '"key": "other|'))
        b = S.AssemblyBuilder(S.Resolver([]), S.AsmReport("t"), cache=cache)
        assert b._cached(f, []) is None


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
