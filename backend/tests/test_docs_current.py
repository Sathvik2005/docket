"""The generated reference docs (docs/api, docs/reference) match the code (Prompt 15)."""

from intakeflow import docsgen


def test_generated_docs_are_current() -> None:
    assert docsgen.main(["--check"]) == 0, "run `python -m intakeflow.docsgen` and commit"
