"""Load decoded Parasolid node lists out of a SolidWorks .SLDPRT.

Uses sldprt2xt for container/carve/decode.  Native parts keep their bodies in
Contents/Config-N-Partition; imported (vendor) parts keep an empty partition and
the bodies live as separate transmits in Config-N-FeatureBodies/LocalBodies.

A part can have both: a native body in the partition plus imported bodies that
no later feature touched (a box machined in SolidWorks, with its imported
gasket, latches and inserts).  Those imported bodies are stored only in
LocalBodies, which also keeps the import-time copy of every imported body,
including ones a later feature modified (their result is in the partition),
combined, deleted or hid.  ``imported_extras`` picks the live, shown ones:

- ``BODY_IN_LIGHTWEIGHT_PERM`` (a Parasolid body attribute SolidWorks writes)
  is 1 on every final body of every part seen (partition bodies and the
  LocalBodies bodies of imported parts) and 0 on import-time copies that a
  later feature consumed or that were deleted.  Only 1 is taken.
- Each LocalBodies record starts with the body's name (an MFC string,
  ``FF FE FF <len> <UTF-16>``).  ``Contents/DisplayLists`` (the tessellation
  of the saved configuration) names the bodies shown; when it names any body
  of a LocalBodies stream, records it does not name are hidden and skipped.
- A body whose ``ATOM_ID_2001`` is already in the partition, or a transmit
  already taken, is not taken twice.

Configurations: a part file stores geometry for the configuration active when
it was saved (sometimes one or two more, e.g. a sheet-metal flat pattern).  The
id -> name map lives in ``swXmlContents/Features`` (``Features__ZLB``, zlib, in
older files): each ``swModel`` carries ``swConfigurationId`` (the N of
``Config-N-*``) and ``swConfigurationName``; ``swConfigurationList`` flags the
most recent (active) one.  ``docProps/Config-N-Properties.xml`` carries the
custom properties but no name.
"""
from __future__ import annotations
import hashlib
import re
import zlib
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from sldprt2xt.container import open_container
from sldprt2xt.carve import carve
from sldprt2xt.parasolid import read_binary_transmit, BINARY_MAGIC, TransmitError, extract_transmits
from sldprt2xt.builtin import base_schema
from sldprt2xt.xt.binary import parse_nodes

NS = "{http://www.solidworks.com/sw2003/schema}"
_CFG_RE = re.compile(r"Config-(\d+)-")


@dataclass
class PartConfigs:
    names: dict = field(default_factory=dict)   # config id (str) -> name
    active: str | None = None                   # id of the most recently active configuration

    def id_of(self, name: str) -> str | None:
        return next((i for i, n in self.names.items() if n == name), None)


def config_of_stream(stream: str) -> str | None:
    """Config id a transmit came from ('Contents/Config-2276-Partition' -> '2276')."""
    m = _CFG_RE.search(stream)
    return m.group(1) if m else None


def read_configs(c) -> PartConfigs:
    """Configuration id -> name map of an opened part container."""
    blobs = {b.name: b.data for b in c.blobs}
    xml = blobs.get("swXmlContents/Features")
    if xml is None and "swXmlContents/Features__ZLB" in blobs:
        d = blobs["swXmlContents/Features__ZLB"]
        i = d.find(b"x\x01")
        try:
            xml = zlib.decompress(d[i:]) if i >= 0 else None
        except zlib.error:
            xml = None
    pc = PartConfigs()
    if not xml:
        return pc
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return pc
    for m in root.iter(NS + "swModel"):
        if m.get("swConfigurationId") is not None:
            pc.names.setdefault(m.get("swConfigurationId"), m.get("swConfigurationName", ""))
    for cf in root.iter(NS + "swConfiguration"):
        if cf.get("swMostRecentConfiguration") == "YES":
            pc.active = cf.get("swID")
            if pc.active is not None and pc.active not in pc.names:
                pc.names[pc.active] = cf.get("swName", "")
    return pc


def part_configs(path) -> PartConfigs:
    return read_configs(open_container(Path(path)))


def _decode_transmit(t):
    header = {}
    nodes, layouts = parse_nodes(t.data, t.body_offset, base_schema(), current=None, header=header)
    return nodes


def select_config(out, configs: PartConfigs, config: str | None):
    """When bodies of several configurations are stored (sheet metal keeps its
    flat pattern), keep only the requested one, else the active one."""
    ids = {config_of_stream(s) for s, _, _ in out}
    if len(ids) < 2:
        return out
    want = configs.id_of(config) if config else None
    for pick in (want, configs.active):
        if pick in ids:
            return [x for x in out if config_of_stream(x[0]) == pick]
    return out


def load_transmits(path, config: str | None = None):
    """Return [(source_name, transmit, nodes)] for every body-carrying transmit.

    ``config`` (a configuration name) selects among several stored
    configurations; ``stored_config_ids`` tells which one was returned.
    """
    configs, out = load_all(path)
    return select_config(out, configs, config)


def load_all(path):
    """(PartConfigs, every body-carrying transmit of every stored configuration)."""
    c = open_container(Path(path))
    configs = read_configs(c)
    out = []
    for stream, ts in extract_transmits(c).items():
        if "GhostPartition" in stream:
            continue
        for t in ts:
            if t.guise == "partition":
                nodes = _decode_transmit(t)
                if any(n.name == "BODY" for n in nodes):
                    out.append((stream, t, nodes))
    if out:
        return configs, out + imported_extras(c, out)
    seen = set()
    for b in c.blobs:
        if not b.name.endswith("FeatureBodies/LocalBodies"):
            continue
        for stream, t, nodes, _name in _local_bodies(b, seen):
            out.append((stream, t, nodes))
    return configs, out


_MFC_STR = re.compile(rb"\xff\xfe\xff(.)", re.S)
_NAME_GAP = 64     # bytes between a LocalBodies record name and its transmit (14 and 22 seen)


def mfc_strings(data: bytes) -> list[tuple[int, str]]:
    """(offset, text) of every short MFC CString (``FF FE FF <len> <UTF-16>``)."""
    out = []
    for m in _MFC_STR.finditer(data):
        n = m.group(1)[0]
        raw = data[m.end():m.end() + 2 * n]
        if n and len(raw) == 2 * n:
            try:
                out.append((m.start(), raw.decode("utf-16-le")))
            except UnicodeDecodeError:
                pass
    return out


def _local_bodies(blob, seen: set):
    """[(stream, transmit, nodes, record name)] of one LocalBodies stream;
    ``seen`` (transmit hashes) drops repeats."""
    names = mfc_strings(blob.data)
    out = []
    prev = 0
    for r in carve(blob.data, scan_bare=False):
        if not r.data.startswith(BINARY_MAGIC):
            continue
        # the record's name: a string ending just before the transmit (carved
        # sections are compressed in the stream, so offsets are stream offsets)
        name = next((s for o, s in reversed(names)
                     if prev <= o and 0 <= r.offset - (o + 4 + 2 * len(s)) <= _NAME_GAP), None)
        prev = r.offset
        h = hashlib.sha1(r.data).hexdigest()
        if h in seen:
            continue
        seen.add(h)
        try:
            t = read_binary_transmit(r.data)
        except TransmitError:
            continue
        nodes = _decode_transmit(t)
        if any(n.name == "BODY" for n in nodes):
            out.append((f"{blob.name}@{r.offset}", t, nodes, name))
    return out


def body_attributes(nodes) -> list[dict]:
    """Per BODY node: {attribute definition name: value} (a single value
    unwrapped, else the list)."""
    by = {n.index: n for n in nodes}
    defs = {}
    for n in nodes:
        if n.name == "ATTRIB_DEF":
            idn = by.get(n.values.get("identifier"))
            if idn is not None and isinstance(idn.values.get("string"), list):
                defs[n.index] = bytes(idn.values["string"]).decode("latin1")
    per = {n.index: {} for n in nodes if n.name == "BODY"}
    for n in nodes:
        if n.name != "ATTRIBUTE":
            continue
        a = per.get(n.values.get("owner"))
        if a is None:
            continue
        f = n.values.get("fields")
        f = f if isinstance(f, list) else [f]
        vals = [by[x].values.get("values") for x in f if x in by]
        a[defs.get(n.values.get("definition"), "?")] = vals[0] if len(vals) == 1 else vals
    return list(per.values())


def _flag(a: dict, key: str):
    v = a.get(key)
    return v[0] if isinstance(v, list) and len(v) == 1 else v


def imported_extras(c, partition) -> list:
    """Imported bodies of a part whose partition is not empty: the live, shown
    LocalBodies bodies of the configurations stored in ``partition`` that are
    not already there (module docstring)."""
    ids = {config_of_stream(s) for s, _, _ in partition}
    atoms = {_flag(a, "ATOM_ID_2001") for _, _, nodes in partition for a in body_attributes(nodes)} - {None}
    seen = {hashlib.sha1(t.data).hexdigest() for _, t, _ in partition if getattr(t, "data", None) is not None}
    blobs = {b.name: b.data for b in c.blobs}
    shown = {s for _, s in mfc_strings(blobs.get("Contents/DisplayLists", b""))}
    out = []
    for b in c.blobs:
        if not b.name.endswith("FeatureBodies/LocalBodies") or config_of_stream(b.name) not in ids:
            continue
        recs = _local_bodies(b, seen)
        filter_shown = any(name in shown for *_, name in recs)
        for stream, t, nodes, name in recs:
            attrs = body_attributes(nodes)
            if not attrs or any(_flag(a, "BODY_IN_LIGHTWEIGHT_PERM") != 1 for a in attrs):
                continue    # consumed, deleted, or no flag: not a final body
            if any(_flag(a, "ATOM_ID_2001") in atoms for a in attrs):
                continue    # already in the partition
            if filter_shown and name not in shown:
                continue    # hidden in the saved configuration
            out.append((stream, t, nodes))
    return out


def stored_config_ids(transmits) -> list[str]:
    """Config ids whose stored bodies ``load_transmits`` returned."""
    return sorted({i for s, _, _ in transmits if (i := config_of_stream(s)) is not None})
