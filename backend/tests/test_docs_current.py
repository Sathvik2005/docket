"""The generated reference docs (docs/api, docs/reference) match the code (Prompt 15)."""

from docket import docsgen


def test_generated_docs_are_current() -> None:
    assert docsgen.main(["--check"]) == 0, "run `python -m docket.docsgen` and commit"
