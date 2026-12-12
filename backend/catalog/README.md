# Edge-case catalogs (design time)

One file per document type plus `generic.yaml` for cross-type cases (design doc 08).
Every scenario's `covers:` IDs must exist here (enforced by `tests/classification/test_catalog.py`).
`review_status: draft` means no human reviewer has signed the entry yet; doc 08 requires
human review before a catalog is relied on.
