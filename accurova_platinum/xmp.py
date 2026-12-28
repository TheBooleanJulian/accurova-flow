"""Read Lightroom's ratings, labels, rejects and keywords from XMP (P1-22, read side).

Lightroom Classic writes these to a sidecar next to a RAW (`850_8885.xmp`, some tools use
`850_8885.NEF.xmp`) and into the file itself for JPEG/TIFF/DNG. What it records:

- `xmp:Rating` 0..5, and -1 for a rejected photo (Lightroom's pick/reject flags are catalogue
  only; only "rejected" survives into XMP, as rating -1);
- `xmp:Label`, the colour label by name ("Red", "Yellow", "Green", "Blue", "Purple");
- `dc:subject`, the keywords.

Values can be attributes of rdf:Description or child elements; both are read. Nothing here
writes anything: Platinum never writes next to originals without Julian's go-ahead (AGENTS.md rule 1).
"""

from __future__ import annotations

import io
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

NS = {
    "x": "adobe:ns:meta/",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "xmp": "http://ns.adobe.com/xap/1.0/",
    "dc": "http://purl.org/dc/elements/1.1/",
}
LABELS = {"red": "red", "yellow": "yellow", "green": "green", "blue": "blue", "purple": "purple",
          # Lightroom's "Review" style label sets and other languages use other names; keep the five.
          }
MAX_BYTES = 4 * 1024 * 1024
_PACKET = re.compile(rb"<x:xmpmeta[\s\S]*?</x:xmpmeta>")


@dataclass
class XmpData:
    rating: int | None = None          # 0..5
    rejected: bool = False
    label: str | None = None           # one of Platinum's five labels
    keywords: list[str] = field(default_factory=list)
    source: str = ""                   # the file it came from
    mtime: float = 0.0

    @property
    def empty(self) -> bool:
        return self.rating is None and not self.rejected and self.label is None and not self.keywords


def sidecar_for(original: Path) -> Path | None:
    """The XMP sidecar of an original, if there is one (any capitalisation)."""
    folder = original.parent
    try:
        names = {p.name.lower(): p for p in folder.iterdir() if p.suffix.lower() == ".xmp"}
    except OSError:
        return None
    for candidate in (f"{original.stem}.xmp", f"{original.name}.xmp"):
        hit = names.get(candidate.lower())
        if hit is not None:
            return hit
    return None


def parse(packet: bytes | str) -> XmpData:
    """Parse an XMP packet (sidecar contents or the packet embedded in a file)."""
    data = XmpData()
    text = packet.encode("utf-8", "replace") if isinstance(packet, str) else packet
    m = _PACKET.search(text)
    if m:
        text = m.group(0)
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return data
    for desc in root.iter(f"{{{NS['rdf']}}}Description"):
        rating = desc.get(f"{{{NS['xmp']}}}Rating")
        if rating is None:
            el = desc.find("xmp:Rating", NS)
            rating = el.text if el is not None else None
        if rating is not None:
            try:
                r = int(float(rating.strip()))
            except ValueError:
                r = None
            if r is not None:
                if r < 0:
                    data.rejected = True
                    data.rating = 0
                else:
                    data.rating = min(5, r)
        label = desc.get(f"{{{NS['xmp']}}}Label")
        if label is None:
            el = desc.find("xmp:Label", NS)
            label = el.text if el is not None else None
        if label and label.strip().lower() in LABELS:
            data.label = LABELS[label.strip().lower()]
        for li in desc.findall("dc:subject/rdf:Bag/rdf:li", NS):
            word = (li.text or "").strip()
            if word and word not in data.keywords:
                data.keywords.append(word)
    return data


def read_for(original: Path) -> XmpData | None:
    """Lightroom's metadata for an original: its sidecar, else the XMP embedded in it
    (JPEG, TIFF, DNG). None when there is no XMP at all."""
    side = sidecar_for(original)
    try:
        if side is not None:
            st = side.stat()
            if st.st_size > MAX_BYTES:
                return None
            data = parse(side.read_bytes())
            data.source, data.mtime = str(side), st.st_mtime
            return data
        if original.suffix.lower() in (".jpg", ".jpeg", ".tif", ".tiff", ".dng"):
            with original.open("rb") as f:
                head = f.read(MAX_BYTES)   # the packet is near the start of these files
            if b"<x:xmpmeta" not in head:
                return None
            data = parse(head)
            data.source, data.mtime = str(original), original.stat().st_mtime
            return data
    except OSError:
        return None
    return None


# --------------------------------------------------------------------------- writing (D25, approved 2026-12-19)

_LABEL_NAMES = {"red": "Red", "yellow": "Yellow", "green": "Green", "blue": "Blue", "purple": "Purple"}
_DEFAULT_NS = {
    "x": NS["x"], "rdf": NS["rdf"], "xmp": NS["xmp"], "dc": NS["dc"],
    "crs": "http://ns.adobe.com/camera-raw-settings/1.0/",
}
NEW_PACKET = """<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="Accurova Platinum">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/">
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>
<?xpacket end="w"?>"""


def target_sidecar(original: Path) -> Path:
    """The sidecar Platinum writes: the existing one if present, else `name.xmp` beside the RAW."""
    return sidecar_for(original) or original.with_suffix(".xmp")


def _register_namespaces(raw: bytes) -> None:
    try:
        for _, (prefix, uri) in ET.iterparse(io.BytesIO(raw), events=("start-ns",)):
            if prefix and not re.fullmatch(r"ns\d+", prefix):
                try:
                    ET.register_namespace(prefix, uri)
                except ValueError:
                    pass
    except ET.ParseError:
        pass


def _update_description(desc: ET.Element, data: XmpData) -> None:
    xmp = f"{{{NS['xmp']}}}"
    # Platinum owns rating (with -1 = rejected), label and keywords; all other
    # Lightroom/Adobe fields (develop settings, copyright, dates...) are kept.
    for tag in ("Rating", "Label"):
        attr = f"{xmp}{tag}"
        if attr in desc.attrib:
            del desc.attrib[attr]
        for child in list(desc.findall(f"xmp:{tag}", NS)):
            desc.remove(child)
    desc.set(f"{xmp}Rating", "-1" if data.rejected else str(max(0, min(5, int(data.rating or 0)))))
    if data.label:
        desc.set(f"{xmp}Label", _LABEL_NAMES.get(data.label.lower(), data.label))
    for subject in list(desc.findall("dc:subject", NS)):
        desc.remove(subject)
    if data.keywords:
        subject = ET.SubElement(desc, f"{{{NS['dc']}}}subject")
        bag = ET.SubElement(subject, f"{{{NS['rdf']}}}Bag")
        for word in data.keywords:
            li = ET.SubElement(bag, f"{{{NS['rdf']}}}li")
            li.text = word


def render_packet(data: XmpData, existing: bytes | None = None) -> tuple[bytes, bool]:
    """Updated packet bytes and whether an existing sidecar was parsed and preserved."""
    preserved = False
    root = None
    if existing:
        try:
            _register_namespaces(existing)
            root = ET.fromstring(existing)
            preserved = True
        except ET.ParseError:
            root = None
    if root is None:
        for prefix, uri in _DEFAULT_NS.items():
            ET.register_namespace(prefix, uri)
        # Re-parse the inner xmpmeta cleanly (strip processing instructions)
        root = ET.fromstring(NEW_PACKET.split("?>", 1)[1].rsplit("<?", 1)[0])
    rdf = root.find("rdf:RDF", NS)
    if rdf is None:
        rdf = ET.SubElement(root, f"{{{NS['rdf']}}}RDF")
    descs = list(root.iter(f"{{{NS['rdf']}}}Description"))
    if descs:
        desc = descs[0]
    else:
        desc = ET.SubElement(rdf, f"{{{NS['rdf']}}}Description")
        desc.set(f"{{{NS['rdf']}}}about", "")
    _update_description(desc, data)
    body = ET.tostring(root, encoding="utf-8", xml_declaration=False).decode("utf-8")
    packet = f'<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n{body}\n<?xpacket end="w"?>'
    return packet.encode("utf-8"), preserved


def write_for(original: Path, *, rating: int = 0, rejected: bool = False, label: str | None = None,
              keywords: list[str] | None = None) -> tuple[str, Path | None]:
    """Write/merge Platinum's rating, reject, label and keywords into the RAW's XMP sidecar.

    Returns (status, sidecar): status is "unchanged", "created", "updated", "skipped" or
    "failed". The RAW itself is never opened for writing. Non-RAW originals are skipped
    because Lightroom stores their metadata embedded in the file (read-only in Platinum).
    """
    if original.suffix.lower() in (".jpg", ".jpeg", ".tif", ".tiff", ".dng"):
        return "skipped", None
    desired = XmpData(rating=0 if rejected else max(0, min(5, int(rating or 0))), rejected=bool(rejected),
                      label=label.lower() if label else None,
                      keywords=[str(k).strip() for k in (keywords or []) if str(k).strip()])
    side = target_sidecar(original)
    try:
        existed = side.is_file()
        if existed:
            st = side.stat()
            if st.st_size > MAX_BYTES:
                return "failed", side
            old = parse(side.read_bytes())
            if (old.rating or 0) == (desired.rating or 0) and old.rejected == desired.rejected \
                    and old.label == desired.label and old.keywords == desired.keywords:
                return "unchanged", side
            existing = side.read_bytes()
        else:
            existing = None
        packet, preserved = render_packet(desired, existing)
        tmp = side.with_name(side.name + ".part")
        tmp.write_bytes(packet)
        os.replace(tmp, side)
        if not existed:
            return "created", side
        return "updated", side
    except OSError:
        return "failed", side
