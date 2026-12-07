"""Imported bodies next to a native partition body (sldload.imported_extras).

No public sample has both, so the case is assembled from two public sample
parts: the partition stream of a native cube and the LocalBodies stream of a
part with five imported bodies (named Pin-1..4-solid1, Body-1-solid1),
packed into one in-memory container.  Body-1 happens to carry the same
ATOM_ID_2001 (101) as the cube, which stands in for an imported body whose
modified version is already in the partition.  ``Contents/DisplayLists`` is
synthesised to name the bodies shown.  Needs samples/fetch.sh.

    .venv/bin/python tests/test_imported_bodies.py
"""
import sys
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

from sldprt2xt.container import open_container
import sldload

CUBE = HERE / "samples" / "parts" / "C00_cube_10mm.SLDPRT"
IMPORTED = HERE / "samples" / "asm-pickering120" / "Pickering120.SLDPRT"


def blob(path, name):
    return next(b for b in open_container(path).blobs if b.name == name)


def mfc(s):
    return b"\xff\xfe\xff" + bytes([len(s)]) + s.encode("utf-16-le")


def load(blobs):
    """sldload.load_all on an in-memory container; returns the stream names."""
    fake = SimpleNamespace(blobs=[SimpleNamespace(name=n, data=d) for n, d in blobs])
    orig = sldload.open_container
    sldload.open_container = lambda p: fake
    try:
        configs, out = sldload.load_all("fake.SLDPRT")
    finally:
        sldload.open_container = orig
    return [s for s, _, _ in sldload.select_config(out, configs, None)]


def parts():
    p = blob(CUBE, "Contents/Config-0-Partition")
    lb = blob(IMPORTED, "Config-0-FeatureBodies/LocalBodies")
    return (p.name, p.data), (lb.name, lb.data)


def have_samples():
    if CUBE.exists() and IMPORTED.exists():
        return True
    print("SKIP: run samples/fetch.sh first")
    return False


def test_shown_imported_bodies_are_added():
    if not have_samples():
        return
    part, lb = parts()
    dl = ("Contents/DisplayLists", b"\0" * 16 + b"".join(
        mfc(n) + b"\0" * 8 for n in ("Pin-1-solid1", "Pin-2-solid1", "Pin-3-solid1")))
    got = load([part, lb, dl])
    assert got[0] == "Contents/Config-0-Partition", got
    assert len(got) == 4, got       # cube + the 3 shown pins, not the hidden ones


def test_body_already_in_partition_is_not_added_twice():
    if not have_samples():
        return
    part, lb = parts()
    dl = ("Contents/DisplayLists", b"\0" * 16 + mfc("Body-1-solid1") + b"\0" * 8)
    assert load([part, lb, dl]) == ["Contents/Config-0-Partition"]


def test_all_imported_bodies_without_display_names():
    if not have_samples():
        return
    part, lb = parts()
    got = load([part, lb, ("Contents/DisplayLists", b"\0" * 64)])
    assert len(got) == 5, got       # cube + 4 pins (Body-1 shares the cube's atom id)


def test_consumed_import_copies_are_not_added():
    """BODY_IN_LIGHTWEIGHT_PERM 0 (an import-time copy a later feature
    modified, combined or deleted) or missing: not a final body."""
    if not have_samples():
        return
    part, lb = parts()
    orig = sldload.body_attributes
    for flag in (0, None):
        def fake(nodes, _flag=flag):     # partition flags are not looked at
            out = [{k: v for k, v in a.items() if k != "BODY_IN_LIGHTWEIGHT_PERM"} for a in orig(nodes)]
            if _flag is not None:
                for a in out:
                    a["BODY_IN_LIGHTWEIGHT_PERM"] = _flag
            return out
        sldload.body_attributes = fake
        try:
            got = load([part, lb, ("Contents/DisplayLists", b"\0" * 64)])
        finally:
            sldload.body_attributes = orig
        assert got == ["Contents/Config-0-Partition"], (flag, got)


def test_other_configuration_is_not_mixed_in():
    if not have_samples():
        return
    part, (n, d) = parts()
    got = load([part, (n.replace("Config-0-", "Config-7-"), d)])
    assert got == ["Contents/Config-0-Partition"], got


def test_imported_part_unchanged():
    if not have_samples():
        return
    cfg, out = sldload.load_all(IMPORTED)
    assert len(out) == 5, [s for s, _, _ in out]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
