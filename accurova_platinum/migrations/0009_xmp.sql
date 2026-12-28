-- Migration 0009: Lightroom XMP (P1-22, read side). Additive.
-- keywords: JSON list from dc:subject. xmp_mtime: modified time of the XMP last read for this
-- photo, so "read Lightroom's changes" only picks up sidecars edited since.
ALTER TABLE assets ADD COLUMN keywords TEXT;
ALTER TABLE assets ADD COLUMN xmp_mtime REAL;
