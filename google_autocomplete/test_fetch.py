"""Offline tests for the Google autocomplete transport: the links each call
is sent to, how an answer is classified, and what a retry does on one exit
(test_exits.py: what it does when there is one behind it). No network: the
thread's session is replaced by a recorder.

    python -m pytest google_autocomplete/test_fetch.py -q
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
from google_autocomplete import fetch  # noqa: E402
from scraper_utils.testing import hosted_only  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
EMPTY = ")]}'\n[[],{}]"


def raw(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as f:
        return f.read()


class Response:
    def __init__(self, status_code=200, text=EMPTY):
        self.status_code, self.text, self.headers = status_code, text, {}


class Cookies(dict):
    pass


class Recorder:
    """A session that answers from a list and keeps what it was asked."""

    def __init__(self, answers=None):
        self.answers = list(answers or [])
        self.calls = []
        self.cookies = Cookies()

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        self.cookies["NID"] = "set by the answer"
        answer = self.answers.pop(0) if self.answers else Response()
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def session(monkeypatch):
    recorder = Recorder()
    dropped = []
    monkeypatch.setattr(fetch, "_session", lambda exit: recorder)
    monkeypatch.setattr(fetch, "_drop_session", lambda exit: dropped.append(exit))
    monkeypatch.setattr(config, "GOOGLE_AUTOCOMPLETE_FALLBACK_EXITS", ())
    monkeypatch.setattr(config, "RETRY_BACKOFF", 0)
    recorder.dropped = dropped
    return recorder


def link(session):
    return session.calls[-1][0]


# ---- the links -----------------------------------------------------------------------

def test_the_home_box(session):
    fetch.fetch_suggestions("coffee m", "web", "US", "en", 8)
    assert link(session) == ("https://www.google.com/complete/s?q=coffee%20m&cp=8&client=gws-wiz&xssi=t&gs_pcrt=undefined"
                             "&hl=en&gl=us&authuser=0&dpr=1")
    url, kwargs = session.calls[-1]
    assert kwargs["headers"] is fetch.HOME_BOX_HEADERS and kwargs["allow_redirects"] is False
    assert kwargs["timeout"] == fetch.TIMEOUT


@pytest.mark.parametrize("source, part, headers", [
    ("images", "&client=img&xssi=t&gs_pcrt=undefined&gs_ri=gws-wiz-img&ds=i&hl=en&gl=us", fetch.HOME_BOX_HEADERS),
    ("news", "&client=gws-wiz-news&xssi=t&gs_pcrt=undefined&ds=n&hl=en&gl=us", fetch.NEWS_BOX_HEADERS),
    ("videos", "&client=gws-wiz-modeless-video&xssi=t&gs_pcrt=undefined&ds=v&hl=en&gl=us", fetch.RESULTS_BOX_HEADERS),
    ("shopping", "&client=gws-wiz-modeless-shopping&xssi=t&gs_pcrt=undefined&ds=sh&hl=en&gl=us", fetch.RESULTS_BOX_HEADERS),
])
def test_every_tab_sends_its_own_client(session, source, part, headers):
    fetch.fetch_suggestions("coffee", source, "US", "en", 6)
    assert link(session).startswith("https://www.google.com/complete/s?q=coffee&cp=6") and part in link(session)
    assert session.calls[-1][1]["headers"] is headers


def test_the_youtube_box(session):
    session.answers.append(Response(text=raw("youtube_coffee.js")))
    data = fetch.fetch_suggestions("coffee", "youtube", "DE", "de", 6)
    assert link(session) == ("https://www.youtube.com/complete/search?ds=yt&hl=de&gl=de&client=youtube&gs_ri=youtube"
                             "&h=180&w=320&ytvs=1&gs_id=6&q=coffee&cp=6")
    assert session.calls[-1][1]["headers"]["referer"] == "https://www.youtube.com/"
    assert data[0] == "coffee" and len(data[1]) == 14


def test_the_query_is_written_as_the_page_writes_it(session):
    fetch.fetch_suggestions("café & कॉफी ", "web", "IN", "hi", 12)
    assert "?q=caf%C3%A9%20%26%20%E0%A4%95%E0%A5%89%E0%A4%AB%E0%A5%80%20&cp=12&" in link(session)
    assert "&hl=hi&gl=in&" in link(session)


def test_the_address_bar_call(session):
    fetch.fetch_address_bar("coffee", "web", "US", "en", 6)
    assert link(session) == "https://www.google.com/complete/s?q=coffee&cp=6&client=chrome&xssi=t&hl=en&gl=us&authuser=0&dpr=1"
    fetch.fetch_address_bar("coffee", "shopping", "US", "en", 6)
    assert "&client=chrome&xssi=t&ds=sh&hl=en" in link(session)
    fetch.fetch_address_bar("coffee", "youtube", "US", "en", 6)
    assert "&client=chrome&xssi=t&ds=yt&hl=en" in link(session)
    calls = len(session.calls)
    assert fetch.fetch_address_bar("coffee", "videos", "US", "en", 6) is None      # it answers no rows for videos
    assert len(session.calls) == calls


def test_the_empty_box(session):
    fetch.fetch_trending("DE", "de-DE")
    assert link(session) == ("https://www.google.com/complete/s?q&cp=0&client=gws-wiz&xssi=t&gs_pcrt=2&hl=de-DE&gl=de"
                             "&authuser=0&dpr=1&nolsbt=1")


def test_the_box_of_a_result_page(session):
    fetch.fetch_related("iphone 17", "US", "en")
    assert link(session) == ("https://www.google.com/complete/s?q&cp=0&client=gws-wiz-serp&xssi=t&gs_pcrt=2&hl=en&gl=us"
                             "&authuser=0&pq=iphone%2017&dpr=1&nolsbt=1")
    assert session.calls[-1][1]["headers"] is fetch.RESULTS_BOX_HEADERS


def test_the_maps_box(session):
    fetch.fetch_places("pizza hut", "US", "en", 40.7128, -74.006)
    url = link(session)
    assert url.startswith("https://www.google.com/s?tbm=map&gs_ri=maps&suggest=p&authuser=0&hl=en&gl=us&q=pizza+hut&ech=9"
                          "&pb=!2i9!4m12!1m3!1d131378.7138227489!2d-74.006!3d40.7128!2m3!1f0!2f0!3f0!3m2!1i1366!2i900!4f13.1!7i20")
    assert url.endswith("!69i805!77b1") and "%21" not in url
    assert "!22m3" not in url                       # the page's own event id is left out
    assert session.calls[-1][1]["headers"]["x-maps-diversion-context-bin"] == "CAE="


@pytest.mark.parametrize("country, centre", [("US", "!2d-74.01!3d40.71!"), ("GB", "!2d-0.13!3d51.51!"), ("in", "!2d72.88!3d19.07!")])
def test_the_maps_box_without_a_location_opens_on_the_country(session, country, centre):
    fetch.fetch_places("pizza", country, "en")
    assert f"&gl={country.lower()}&q=pizza&ech=5&pb=!2i5!4m12!1m3!1d131378.7138227489{centre}" in link(session)
    fetch.fetch_places("pizza", country, "en", 48.8566, 2.3522)             # a location wins
    assert "!1d131378.7138227489!2d2.3522!3d48.8566!" in link(session)


def test_every_country_the_api_accepts_has_a_place_on_the_map():
    import schema_fields
    from google_autocomplete.country_centres import COUNTRY_CENTRES
    assert set(COUNTRY_CENTRES) == set(schema_fields.COUNTRY_CODES)
    assert all(-90 <= latitude <= 90 and -180 <= longitude <= 180 for latitude, longitude in COUNTRY_CENTRES.values())


def test_every_header_set_is_a_script_request():
    for headers in (fetch.HOME_BOX_HEADERS, fetch.RESULTS_BOX_HEADERS, fetch.NEWS_BOX_HEADERS, fetch.YOUTUBE_BOX_HEADERS,
                    fetch.MAPS_BOX_HEADERS):
        assert headers["accept"] == "*/*" and headers["sec-fetch-mode"] == "cors"
        assert headers["sec-fetch-user"] is None and headers["upgrade-insecure-requests"] is None
        assert not {"cookie", "user-agent", "accept-language", "x-goog-visitor-id"} & set(headers)


# ---- answers -------------------------------------------------------------------------

def test_an_answer_is_decoded_and_its_cookie_forgotten(session):
    session.answers.append(Response(text=raw("web_coffee.txt")))
    data = fetch.fetch_suggestions("coffee", "web", "US", "en", 6)
    assert len(data[0]) == 10
    assert session.cookies == {}


def test_a_400_is_a_bad_request_and_is_not_retried(session):
    session.answers.append(Response(400, raw("query_too_long_400.html")))
    with pytest.raises(fetch.GoogleAutocompleteBadRequest) as e:
        fetch.fetch_suggestions("x" * 101, "web", "US", "en", 101)
    assert "100 characters" in str(e.value)
    assert len(session.calls) == 1 and not session.dropped


@pytest.mark.parametrize("answer, error", [
    (Response(429, "rate"), fetch.GoogleAutocompleteBlocked),
    (Response(403, "no"), fetch.GoogleAutocompleteBlocked),
    (Response(302, ""), fetch.GoogleAutocompleteBlocked),                     # the redirect to the check page
    (Response(200, "<html><title>Sorry...</title></html>"), fetch.GoogleAutocompleteBlocked),
    (Response(500, "oops"), fetch.GoogleAutocompleteUpstreamError),
    (TimeoutError("slow"), fetch.GoogleAutocompleteUpstreamError),
])
def test_a_refusal_is_retried_on_a_fresh_session(session, answer, error):
    session.answers += [answer] * config.MAX_RETRIES
    with pytest.raises(error):
        fetch.fetch_trending("US", "en")
    assert len(session.calls) == config.MAX_RETRIES and len(session.dropped) == config.MAX_RETRIES
    assert session.cookies == {}


def test_a_retry_that_passes_answers(session):
    session.answers += [Response(429, "rate"), Response(text=raw("trending_us.txt"))]
    assert len(fetch.fetch_trending("US", "en")[0]) == 10
    assert len(session.calls) == 2 and len(session.dropped) == 1


def test_blocked_is_also_the_shared_blocked():
    from scraper_errors import BadRequest, Blocked, UpstreamError
    assert issubclass(fetch.GoogleAutocompleteBlocked, Blocked)
    assert issubclass(fetch.GoogleAutocompleteBlocked, fetch.GoogleAutocompleteUpstreamError)
    assert issubclass(fetch.GoogleAutocompleteUpstreamError, UpstreamError)
    assert issubclass(fetch.GoogleAutocompleteBadRequest, BadRequest)


# ---- language ------------------------------------------------------------------------

@hosted_only
@pytest.mark.parametrize("country, language", [("US", "en-US"), ("DE", "de-DE"), ("BR", "pt-BR"), ("JP", "ja-JP"),
                                               ("IN", "en-IN"), ("PT", "pt-PT")])
def test_language_of(country, language):
    assert fetch.language_of(country) == language
