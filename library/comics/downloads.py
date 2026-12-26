"""Comics in the shared download pipeline (downloads/pipeline.py): which
issues are wanted, what to search for, how a release is judged, and how a
finished download's files become issues."""

import logging

from flask import url_for
from sqlalchemy.orm import joinedload

from ..downloads import indexers, pipeline
from ..downloads.models import KIND_COMIC, WANTED, Download
from . import files, names
from .models import ComicIssue, ComicSeries

logger = logging.getLogger(__name__)


def _issue_year(issue: ComicIssue) -> int | None:
    when = issue.cover_date or issue.store_date
    return when.year if when else None


def _release_years(issue: ComicIssue) -> set[int]:
    """The years a release of an issue can carry: its own, or its series' first."""
    return {year for year in (_issue_year(issue), issue.series.start_year) if year}


def _mismatch(parsed: names.ParsedName, issue: ComicIssue) -> str | None:
    """Why a release isn't the issue; None when it is."""
    if parsed.trade:
        return "A collection"
    if parsed.number is None:
        return "No issue number"
    if parsed.number != names.normalize_number(issue.number):
        return f"Issue #{parsed.number}"
    if parsed.annual != ("annual" in issue.series.name.lower()):
        return "Annual" if parsed.annual else "Not the annual"
    if names.series_similarity(parsed.series, issue.series.name) < files.SERIES_MATCH:
        return f"Another series ({parsed.series})"
    years = _release_years(issue)
    if parsed.year and years and min(abs(parsed.year - year) for year in years) > 1:
        return f"From {parsed.year}"
    return None


def score_release(release: indexers.Release, issue: ComicIssue, opts: dict, blocked: set[str]) -> float | None:
    """How good a release is for an issue, or None when it isn't that issue.
    Sets release.note to why, for the manual search list."""
    parsed = names.parse(release.title)
    release.note = (
        ("Failed before" if release.title in blocked else None)
        or _mismatch(parsed, issue)
        or release.objection(opts, opts.get("max_size_mb"))
        or ""
    )
    if release.note:
        return None
    score = names.series_similarity(parsed.series, issue.series.name) + release.bonus(opts)
    if parsed.year in _release_years(issue):
        score += 0.05
    return score


def _query_name(series: ComicSeries) -> str:
    return " ".join(series.name.replace(":", " ").replace("/", " ").split())


def wanted_issues() -> list[ComicIssue]:
    """Wanted issues that are out, newest first."""
    issues = ComicIssue.query.options(joinedload(ComicIssue.series)).filter_by(status=WANTED).all()
    return sorted((i for i in issues if i.released), key=lambda i: i.release_date or i.added_at.date(), reverse=True)


def wanted_by_series() -> list[tuple[ComicSeries, list[ComicIssue]]]:
    """Wanted issues that are out, a group per series, newest first."""
    groups: dict[ComicSeries, list[ComicIssue]] = {}
    for issue in wanted_issues():
        groups.setdefault(issue.series, []).append(issue)
    return list(groups.items())


class ComicKind:
    name = KIND_COMIC
    fk = "issue_id"

    def wanted(self) -> list[ComicIssue]:
        return wanted_issues()

    def queries(self, issue: ComicIssue) -> list[str]:
        """The series by name (one search covers many issues), then the
        series and the zero-padded number."""
        name = _query_name(issue.series)
        number = names.normalize_number(issue.number) or ""
        return [name, f"{name} {number.zfill(3) if number.isdigit() else number}"]

    def score(self, release, issue, opts, blocked):
        return score_release(release, issue, opts, blocked)

    def import_files(self, download: Download, paths: list[str], keep: bool) -> None:
        found = [f for f in paths if names.is_comic_file(f)]
        if not found:
            raise pipeline.ImportFilesError("The download has no comic file in it.")
        target = download.issue
        if len(found) == 1 and target is not None:
            files.import_file(found[0], target, remove_source=not keep)
        else:
            for file in found:
                match = files.match_file(file)
                if match.issue:
                    files.import_file(file, match.issue, remove_source=not keep)
        if target is not None and not target.filename:
            raise pipeline.ImportFilesError("None of its files matched the issue.")

    def label(self, issue: ComicIssue) -> str:
        return f"{issue.series.display_name} #{issue.number}"

    def link(self, issue: ComicIssue) -> str:
        return url_for("comics.series_page", series_id=issue.series_id)


kind = ComicKind()


# Shorthands for comics code and tests.
def find_releases(issue: ComicIssue, cache: dict | None = None):
    return pipeline.find_releases(KIND_COMIC, issue, cache)


def grab(issue: ComicIssue, release: indexers.Release) -> Download:
    return pipeline.grab(KIND_COMIC, issue, release)


def search_issue(issue: ComicIssue, cache: dict | None = None, *, raise_client_errors: bool = False) -> Download | None:
    return pipeline.search_item(KIND_COMIC, issue, cache, raise_client_errors=raise_client_errors)


def add_by_hand(path: str, issue: ComicIssue) -> None:
    """File a comic you chose as an issue; its download, if any, is done.
    ArchiveError when it can't be read."""
    files.import_file(path, issue)
    pipeline.mark_imported(KIND_COMIC, [issue.id])
