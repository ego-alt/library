"""Issues and covers as the pages and their JSON show them."""

from flask import url_for

from .models import ComicIssue, ComicProgress, ComicSeries


def _cover(issue: ComicIssue, width: int = 300) -> str | None:
    if issue.filename:
        return url_for("comics.issue_cover", issue_id=issue.id, w=width, v=issue.file_size or 0)
    return issue.cover_url


def series_cover(series: ComicSeries) -> str | None:
    """The provider's, else its first file's first page."""
    if series.cover_url or not series.issues_with_files:
        return series.cover_url
    return _cover(series.issues_with_files[0])


def issue_json(issue: ComicIssue, progress: ComicProgress | None = None) -> dict:
    return {
        "id": issue.id,
        "series_id": issue.series_id,
        "series": issue.series.display_name,
        "number": issue.number,
        "title": issue.title,
        "date": issue.release_date.isoformat() if issue.release_date else None,
        "released": issue.released,
        "status": issue.status,
        "cover": _cover(issue),
        "has_file": bool(issue.filename),
        "pages": issue.page_count,
        "size": issue.file_size,
        "original_filename": issue.original_filename,
        "page": progress.page if progress else 0,
        "finished": bool(progress and progress.finished),
    }
