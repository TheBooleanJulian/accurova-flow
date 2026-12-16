"""Read Lightroom's ratings, labels, rejects and keywords from XMP (P1-22, read side).

Lightroom Classic writes these to a sidecar next to a RAW (`850_8885.xmp`, some tools use
`850_8885.NEF.xmp`) and into the file itself for JPEG/TIFF/DNG. What it records:

- `xmp:Rating` 0..5, and -1 for a rejected photo (Lightroom's pick/reject flags are catalogue
  only; only "rejected" survives into XMP, as rating -1);
- `xmp:Label`, the colour label by name ("Red", "Yellow", "Green", "Blue", "Purple");
- `dc:subject`, the keywords.

Values can be attributes of rdf:Description or child elements; both are read. Nothing here
writes anything: Flow never writes next to originals without Julian's go-ahead (AGENTS.md rule 1).
"""

from __future__ import annotations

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
    label: str | None = None           # one of Flow's five labels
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
