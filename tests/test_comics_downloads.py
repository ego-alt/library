import json
from datetime import date
from urllib.parse import parse_qs

import httpx
import pytest

from library import settings
from library.comics import downloads, providers
from library.comics.models import ComicIssue, ComicSeries
from library.downloads import clients, indexers, pipeline
from library.downloads.models import (
    DL_CANCELLED,
    DL_DONE,
    DL_DOWNLOADING,
    DL_FAILED,
    DL_IMPORTING,
    DOWNLOADED,
    SKIPPED,
    SNATCHED,
    WANTED,
)
from library.downloads.models import Download as ComicDownload
from library.models import db
from tests.conftest import make_cbz

FEED = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:newznab="http://www.newznab.com/DTD/2010/feeds/attributes/">
<channel>
  <item><title>Saga 066 (2024) (Digital) (Zone-Empire)</title>
    <link>https://idx/getnzb/a?apikey=SECRET</link>
    <pubDate>Wed, 16 Oct 2024 10:00:00 +0000</pubDate>
    <enclosure url="https://idx/getnzb/a.nzb?apikey=SECRET" length="51000000" type="application/x-nzb"/>
    <newznab:attr name="size" value="52000000"/>
    </item>
  <item><title>Saga 066 (2024) (c2c scan)</title>
    <enclosure url="https://idx/b.nzb" length="40000000" type="application/x-nzb"/>
    </item>
  <item><title>Saga 065 (2023) (Digital)</title>
    <enclosure url="https://idx/c.nzb" length="40000000" type="application/x-nzb"/>
    </item>
  <item><title>Saga Vol. 11 (2024) (TPB) (Digital)</title>
    <enclosure url="https://idx/d.nzb" length="400000000" type="application/x-nzb"/>
    </item>
  <item><title>Saga 066 (2024) (webrip)</title>
    <enclosure url="https://idx/e.nzb" length="45000000" type="application/x-nzb"/>
    </item>
  <item><title>Sagas of Old 066 (1999)</title>
    <enclosure url="https://idx/f.nzb" length="45000000" type="application/x-nzb"/>
    </item>
</channel></rss>"""


@pytest.fixture
def issue(app):
    s = ComicSeries(provider="comicvine", provider_id="123", name="Saga", start_year=2012, publisher="Image")
    db.session.add(s)
    i = ComicIssue(series=s, provider_id="66", number="66", sort_number=66, cover_date=date(2024, 10, 1), status=WANTED)
    db.session.add(i)
    db.session.commit()
    return i


def test_parse_feed():
    releases = indexers.parse_feed(FEED, "Geek", "usenet")
    assert len(releases) == 6
    first = releases[0]
    assert first.size == 52000000 and first.published == "2024-10-16" and first.url.endswith("apikey=SECRET")
    assert "url" not in first.public()


def test_parse_feed_error():
    with pytest.raises(indexers.IndexerError, match="refused the API key"):
        indexers.parse_feed('<error code="100" description="Incorrect user credentials"/>', "Geek", "usenet")


def test_search_asks_for_comics():
    seen = {}

    def handler(request):
        seen.update(parse_qs(request.url.query.decode()))
        return httpx.Response(200, text=FEED)

    indexers.search(
        {"name": "Geek", "url": "https://idx", "api_key": "k"}, "Saga", transport=httpx.MockTransport(handler)
    )
    assert seen["t"] == ["search"] and seen["cat"] == ["7030"] and seen["q"] == ["Saga"] and seen["apikey"] == ["k"]


def test_score_release_picks_the_right_issue(app, issue):
    opts = settings.get_all()
    releases = indexers.parse_feed(FEED, "Geek", "usenet")
    scores = {r.title: downloads.score_release(r, issue, opts, set()) for r in releases}
    assert scores["Saga 066 (2024) (Digital) (Zone-Empire)"] > scores["Saga 066 (2024) (webrip)"]
    assert scores["Saga 066 (2024) (c2c scan)"] is None
    assert scores["Saga 065 (2023) (Digital)"] is None
    assert scores["Saga Vol. 11 (2024) (TPB) (Digital)"] is None
    assert scores["Sagas of Old 066 (1999)"] is None
    blocked = {"Saga 066 (2024) (Digital) (Zone-Empire)"}
    assert downloads.score_release(releases[0], issue, opts, blocked) is None and releases[0].note == "Failed before"


class FakeClient:
    name = "sabnzbd"

    def __init__(self):
        self.added, self.states = [], {}

    def add(self, url, title, download_id, protocol="usenet", kind="comic"):
        self.added.append((url, title))
        return f"nzo_{download_id}"

    def state(self, ref):
        return self.states.get(ref, clients.JobState("downloading", 0.4))

    def remove(self, ref):
        pass


@pytest.fixture
def fake_client(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(clients, "client_for", lambda protocol, name=None: client)
    monkeypatch.setattr(clients, "can_download", lambda protocol: True)
    monkeypatch.setattr(
        indexers,
        "search",
        lambda indexer, query, kind="comic", transport=None: indexers.parse_feed(FEED, indexer["name"], "usenet"),
    )
    settings.set_many(
        {"indexers": [{"name": "Geek", "kind": "newznab", "url": "https://idx", "api_key": "k", "enabled": True}]}
    )
    return client


def test_search_grab_download_import(app, comic_dir, tmp_path, issue, fake_client):
    assert pipeline.search_wanted() == 1
    assert fake_client.added[0][1] == "Saga 066 (2024) (Digital) (Zone-Empire)"
    download = ComicDownload.query.one()
    assert download.status == DL_DOWNLOADING and issue.status == SNATCHED

    assert pipeline.check_downloads() == 1
    assert download.progress == 0.4

    done = tmp_path / "complete" / "Saga 066 (2024) (Digital) (Zone-Empire)"
    done.mkdir(parents=True)
    make_cbz(done / "Saga 066 (2024) (Digital) (Zone-Empire).cbz")
    fake_client.states[download.client_ref] = clients.JobState("done", 1.0, str(done))
    assert pipeline.check_downloads() == 0
    assert download.status == DL_DONE
    assert issue.status == DOWNLOADED and issue.filename.endswith("Saga #066 (2024).cbz")
    assert not done.exists()


def test_failed_download_blocks_that_release(app, comic_dir, issue, fake_client):
    pipeline.search_wanted()
    download = ComicDownload.query.one()
    fake_client.states[download.client_ref] = clients.JobState("failed", error="Out of retention")
    pipeline.check_downloads()
    assert download.status == DL_FAILED and download.error == "Out of retention"
    assert issue.status == WANTED
    # The next search takes the next best release.
    pipeline.search_wanted()
    assert fake_client.added[-1][1] == "Saga 066 (2024) (webrip)"


def test_done_but_invisible_path_fails_with_a_hint(app, comic_dir, issue, fake_client):
    pipeline.search_wanted()
    download = ComicDownload.query.one()
    fake_client.states[download.client_ref] = clients.JobState("done", 1.0, "/nowhere/Saga")
    pipeline.check_downloads()
    assert download.status == DL_FAILED and "where finished downloads are" in download.error


def test_an_import_cut_off_by_a_restart_is_done_again(app, comic_dir, tmp_path, issue, fake_client):
    pipeline.search_wanted()
    download = ComicDownload.query.one()
    done = tmp_path / "complete" / "Saga 066"
    done.mkdir(parents=True)
    make_cbz(done / "Saga 066 (2024).cbz")
    fake_client.states[download.client_ref] = clients.JobState("done", 1.0, str(done))
    download.status = DL_IMPORTING  # as finish() leaves it when the worker stops mid-import
    db.session.commit()
    assert pipeline.check_downloads() == 0
    assert download.status == DL_DONE and issue.status == DOWNLOADED


def test_an_import_cut_off_after_its_file_went_in_is_done(app, issue, fake_client):
    pipeline.search_wanted()
    download = ComicDownload.query.one()
    download.status = DL_IMPORTING
    issue.status = DOWNLOADED
    db.session.commit()
    fake_client.states[download.client_ref] = clients.JobState("done", 1.0, "/gone")
    assert pipeline.check_downloads() == 0
    assert download.status == DL_DONE and download.error is None


def test_cancelled_is_its_own_status_and_blocks_that_release(app, admin_client, issue, fake_client):
    pipeline.search_wanted()
    download = ComicDownload.query.one()
    assert admin_client.post(f"/api/downloads/{download.id}/cancel").status_code == 200
    assert download.status == DL_CANCELLED and issue.status == WANTED
    assert admin_client.get("/api/downloads").get_json()["attention"] == []
    pipeline.search_wanted()
    assert fake_client.added[-1][1] == "Saga 066 (2024) (webrip)"


def test_dropping_an_issue_cancels_its_download_and_skips_it(app, admin_client, issue, fake_client):
    pipeline.search_wanted()
    assert admin_client.delete(f"/api/wanted/comic/{issue.id}").status_code == 200
    assert ComicDownload.query.count() == 0 and issue.status == SKIPPED
    assert pipeline.search_wanted() == 0


def test_an_issue_asked_for_again_after_a_drop_starts_afresh(app, admin_client, issue, fake_client):
    pipeline.search_wanted()
    first = ComicDownload.query.one().title
    admin_client.delete(f"/api/wanted/comic/{issue.id}")
    admin_client.post("/comics/api/issues/bulk", json={"ids": [issue.id], "status": WANTED})
    pipeline.search_wanted()
    assert ComicDownload.query.one().title == first


def test_an_issue_thats_here_or_arriving_cant_be_dropped(app, admin_client, issue, fake_client):
    pipeline.search_wanted()
    download = ComicDownload.query.one()
    download.status = DL_IMPORTING
    db.session.commit()
    assert admin_client.delete(f"/api/wanted/comic/{issue.id}").status_code == 409
    issue.status = DOWNLOADED
    db.session.commit()
    assert admin_client.delete(f"/api/wanted/comic/{issue.id}").status_code == 409
    assert issue.status == DOWNLOADED


def test_an_importing_download_cant_be_cancelled(app, admin_client, issue, fake_client):
    pipeline.search_wanted()
    download = ComicDownload.query.one()
    download.status = DL_IMPORTING
    db.session.commit()
    assert admin_client.post(f"/api/downloads/{download.id}/cancel").status_code == 409
    assert admin_client.post(f"/api/downloads/{download.id}/retry").status_code == 409
    assert download.status == DL_IMPORTING


def test_a_downloading_issue_cant_be_wanted_again(app, admin_client, issue, fake_client):
    """Or the next search would grab a second release while the first runs."""
    pipeline.search_wanted()
    for status in (WANTED, SKIPPED):
        r = admin_client.patch(f"/comics/api/issues/{issue.id}", json={"status": status})
        assert r.status_code == 409 and "downloading" in r.get_json()["error"]
    assert issue.status == SNATCHED
    assert (
        admin_client.post("/comics/api/issues/bulk", json={"ids": [issue.id], "status": SKIPPED}).get_json()["changed"]
        == 0
    )
    assert issue.status == SNATCHED


def test_unreleased_issues_are_not_searched(app, issue, fake_client):
    issue.cover_date = date(2999, 1, 1)
    db.session.commit()
    assert pipeline.search_wanted() == 0


def test_sabnzbd_client(app):
    calls = []

    def handler(request):
        q = {k: v[0] for k, v in parse_qs(request.url.query.decode()).items()}
        calls.append(q)
        if q["mode"] == "addurl":
            return httpx.Response(200, json={"status": True, "nzo_ids": ["SABnzbd_nzo_1"]})
        if q["mode"] == "queue":
            return httpx.Response(200, json={"queue": {"slots": []}})
        return httpx.Response(
            200,
            json={
                "history": {
                    "slots": [
                        {"nzo_id": "SABnzbd_nzo_1", "status": "Completed", "storage": "/downloads/complete/Saga 066"}
                    ]
                }
            },
        )

    sab = clients.SABnzbd(
        {"url": "http://sab:8080", "api_key": "k", "category": "comics"}, transport=httpx.MockTransport(handler)
    )
    assert sab.add("https://idx/a.nzb", "Saga 066", 7) == "SABnzbd_nzo_1"
    assert calls[0]["cat"] == "comics" and calls[0]["nzbname"] == "Saga 066 [shelves-7]"
    state = sab.state("SABnzbd_nzo_1")
    assert state.state == "done" and state.path == "/downloads/complete/Saga 066"


def test_finished_folders_as_this_app_sees_them(app, tmp_path):
    def handler(request):
        mode = request.url.params["mode"]
        return httpx.Response(
            200,
            json={
                "version": "4.5",
                "categories": ["*", "comics", "novels"],
                "status": {"completedir": "/downloads/complete"},
            }
            if mode != "history"
            else {},
        )

    def sab(**config):
        return clients.SABnzbd(
            {"url": "http://sab:8080", "api_key": "k", **config}, transport=httpx.MockTransport(handler)
        )

    # The client's own word for its folder, unless Settings holds another.
    assert sab(folder="/data/done").seen_here("/downloads/complete/x") == "/data/done/x"
    assert (
        sab(folder="/data/done", remote_folder="/downloads").seen_here("/downloads/complete/x")
        == "/data/done/complete/x"
    )
    assert sab(folder="/data/done").seen_here("/downloadsother/x") == "/downloadsother/x"
    assert sab().seen_here("/downloads/complete/x") == "/downloads/complete/x"

    about = sab(folder=str(tmp_path)).check()
    assert (
        about["categories"] == ["comics", "novels"]
        and about["folder"] == "/downloads/complete"
        and "problem" not in about
    )
    assert sab(folder=str(tmp_path / "gone")).check()["problem"] == "Folder not found"
    # A folder that's here, but isn't where this client saves.
    assert sab(folder=str(tmp_path), remote_folder="/torrents").check()["problem"] == "Folder not found"


def test_a_mapping_shared_by_both_clients_still_counts(app):
    settings.set_many(
        {
            "path_map": {"remote_path": "/downloads", "local_path": "/data/downloads"},
            "sabnzbd": {"url": "http://sab:8080", "api_key": "k"},
        }
    )
    assert settings.get("sabnzbd")["folder"] == "/data/downloads"
    assert clients.client_for("usenet").seen_here("/downloads/complete/x") == "/data/downloads/complete/x"
    settings.set_many({"sabnzbd": {"url": "http://sab:8080", "api_key": "k", "folder": "", "remote_folder": ""}})
    assert settings.get("sabnzbd")["folder"] == ""


def test_an_indexer_says_what_it_is(app):
    caps = (
        '<caps><server title="Northlight"/><categories><category id="7000" name="Books">'
        '<subcat id="7020" name="EBook"/><subcat id="107030" name="Comics"/></category></categories></caps>'
    )

    def handler(request):
        if request.url.params["t"] == "caps":
            return httpx.Response(200, text=caps)
        if request.url.params["apikey"] != "good":
            return httpx.Response(200, text='<error code="100" description="Incorrect user credentials"/>')
        assert request.url.params["cat"] == "107030"
        return httpx.Response(200, text="<rss><channel/></rss>")

    transport = httpx.MockTransport(handler)
    about = indexers.check({"url": "https://n.example", "api_key": "good", "categories": ""}, transport)
    assert about == {"name": "Northlight", "categories": "107030", "book_categories": "7020"}
    with pytest.raises(indexers.IndexerError, match="refused the API key"):
        indexers.check({"url": "https://n.example", "api_key": "bad"}, transport)


def _qbittorrent(handler):
    return clients.QBittorrent(
        {"url": "http://qb:8081", "username": "u", "password": "p"}, transport=httpx.MockTransport(handler)
    )


def test_qbittorrent_client(app):
    def handler(request):
        path = request.url.path
        if path.endswith("/auth/login"):
            return httpx.Response(200, text="Ok.", headers={"set-cookie": "SID=abc"})
        if path.endswith("/torrents/add"):
            assert b"tags=shelves-3" in request.content
            return httpx.Response(200, text="Ok.")
        if path.endswith("/torrents/info"):
            return httpx.Response(
                200,
                json=[
                    {
                        "hash": "h",
                        "name": "Saga 066",
                        "progress": 1,
                        "state": "stalledUP",
                        "content_path": "/downloads/Saga 066.cbz",
                    }
                ],
            )
        return httpx.Response(404)

    qb = _qbittorrent(handler)
    assert qb.add("magnet:?xt=1", "Saga 066", 3) == "shelves-3"
    state = qb.state("shelves-3")
    assert state.state == "done" and state.path == "/downloads/Saga 066.cbz"


def test_qbittorrent_client_accepts_204_login(app):
    def handler(request):
        if request.url.path.endswith("/auth/login"):
            return httpx.Response(204, headers={"set-cookie": "SID=abc"})
        if request.url.path.endswith("/torrents/add"):
            return httpx.Response(200, text="Ok.")
        return httpx.Response(404)

    qb = _qbittorrent(handler)
    assert qb.add("magnet:?xt=1", "Saga 066", 3) == "shelves-3"


def test_qbittorrent_client_rejects_refused_login(app):
    def handler(request):
        return httpx.Response(403, text="Fails.")

    qb = _qbittorrent(handler)
    with pytest.raises(clients.ClientError):
        qb.check()


def test_comicvine_provider():
    def handler(request):
        assert request.url.params["api_key"] == "key"
        if "/search/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "status_code": 1,
                    "results": [
                        {
                            "id": 49901,
                            "name": "Saga",
                            "start_year": "2012",
                            "publisher": {"name": "Image"},
                            "count_of_issues": 66,
                            "image": {"medium_url": "https://cv/saga.jpg"},
                            "deck": "Space opera",
                        }
                    ],
                },
            )
        if "/issues/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "status_code": 1,
                    "number_of_total_results": 1,
                    "results": [
                        {
                            "id": 1,
                            "issue_number": "1",
                            "name": "Chapter One",
                            "cover_date": "2012-03-01",
                            "store_date": "2012-03-14",
                            "image": {"medium_url": "https://cv/1.jpg"},
                        }
                    ],
                },
            )
        return httpx.Response(200, json={"status_code": 100, "error": "Invalid API Key"})

    cv = providers.ComicVine("key", transport=httpx.MockTransport(handler))
    cv.throttle.interval = 0
    [series] = cv.search_series("saga")
    assert series["provider_id"] == "49901" and series["start_year"] == 2012 and series["publisher"] == "Image"
    [issue] = cv.get_issues("49901")
    assert issue["number"] == "1" and issue["store_date"] == date(2012, 3, 14)
    with pytest.raises(providers.ProviderError, match="Invalid API Key"):
        cv.get_series("49901")


def test_metron_provider_follows_pages():
    def handler(request):
        if request.url.path.endswith("/issue/") and "page" not in request.url.params:
            return httpx.Response(
                200,
                json={
                    "next": "https://metron.cloud/api/issue/?series_id=5&page=2",
                    "results": [{"id": 1, "number": "1", "cover_date": "2020-01-01", "image": "https://m/1.jpg"}],
                },
            )
        if request.url.path.endswith("/issue/"):
            return httpx.Response(
                200, json={"next": None, "results": [{"id": 2, "number": "2", "store_date": "2020-02-05"}]}
            )
        return httpx.Response(401)

    metron = providers.Metron("u", "p", transport=httpx.MockTransport(handler))
    metron.throttle.interval = 0
    assert [i["number"] for i in metron.get_issues("5")] == ["1", "2"]
    with pytest.raises(providers.ProviderError, match="refused"):
        metron.get_series("5")


def test_settings_mask_secrets(app):
    settings.set_many(
        {"comicvine_api_key": "abcdef1234567890", "indexers": [{"name": "Geek", "api_key": "zzzzzzzz9999"}]}
    )
    shown = settings.for_browser()
    assert shown["comicvine_api_key"] == "••••••••7890"
    assert shown["indexers"][0]["api_key"].endswith("9999") and "zzzz" not in json.dumps(shown)
    assert settings.get("comicvine_api_key") == "abcdef1234567890"


def test_search_records_when_and_takes_the_longest_waiting_first(app, issue, fake_client, monkeypatch):
    from datetime import datetime, timedelta, timezone

    other = ComicIssue(
        series=issue.series,
        number="67",
        sort_number=67,
        status=WANTED,
        cover_date=issue.cover_date,
        searched_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    issue.searched_at = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(days=1)
    db.session.add(other)
    db.session.commit()
    seen = []
    monkeypatch.setattr(pipeline, "search_item", lambda kind, item, cache=None, **kw: seen.append(item.id))
    pipeline.search_wanted(limit=1)
    assert seen == [other.id]


def test_client_trouble_is_said_once_not_on_each_download(app, issue, fake_client, monkeypatch):
    pipeline.search_wanted()
    download = ComicDownload.query.one()

    def down(ref):
        raise clients.ClientError("SABnzbd isn't answering. Check its address in Settings.")

    monkeypatch.setattr(fake_client, "state", down)
    assert pipeline.check_downloads() == 1
    assert download.error is None and "isn't answering" in next(iter(pipeline.client_problems.values()))


def test_old_failure_words_are_put_plainly():
    assert clients.plain_error("qBittorrent: missingFiles") == "Its files went missing from qBittorrent."
    assert clients.plain_error("Out of retention") == "Out of retention"


def test_finding_nothing_is_not_an_error(app, admin_client, issue, fake_client, monkeypatch):
    monkeypatch.setattr(indexers, "search", lambda indexer, query, kind="comic", transport=None: [])
    response = admin_client.post(f"/api/wanted/comic/{issue.id}/search")
    assert response.status_code == 200 and response.get_json()["found"] is False
    assert issue.searched_at is not None
