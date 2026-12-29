"""The pipeline's security audit lives in the repo and covers the five areas
it must: how downloads are fetched, whether parsing is isolated, what
privileges the process runs with, network access, and validation."""
from pathlib import Path

DOC = Path(__file__).resolve().parent.parent / "docs" / "security.md"

AREAS = ("Fetching", "Isolation", "Privileges", "Network access", "Validation")


def test_the_audit_report_exists():
    assert DOC.is_file()


def test_the_audit_report_covers_every_area():
    text = DOC.read_text()
    for area in AREAS:
        assert area in text, f"the report does not cover {area}"
