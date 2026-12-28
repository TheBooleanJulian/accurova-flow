"""Card ingest engine, ported from VaultFlow Ingest 1.8.0 (same author, same AGPLv3/commercial
licence). Copies a memory card into the dated vault, skips true duplicates, writes the
copyright into stills, verifies the copy, and only then says the card is safe to format.

The modules are kept close to VaultFlow's so fixes can move between the two. The only
changes are listed at the top of ingest.py. Platinum drives it from accurova_platinum/cards.py.
"""
