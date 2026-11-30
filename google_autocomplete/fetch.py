"""Google autocomplete transport: plain curl_cffi with chrome TLS on the
suggestion calls Google's own search boxes make. No browser, no login, no
cookie and no token: every call answers a fresh visitor. One session per
request thread on the exit config.GOOGLE_AUTOCOMPLETE_EXIT names (the
server's own IP in production); a retryable failure drops the session, so
the retry rides a fresh connection.

The calls, each sent as its page sends it (read from the pages on
2026-11-27; the headers are the page's own):

  www.google.com/complete/s        the search boxes of Google Search
      ?q=<text>&cp=<caret>&client=<the box>&xssi=t&gs_pcrt=undefined&hl=<language>&gl=<country>&authuser=0&dpr=1
      client   gws-wiz (the home page), img + gs_ri=gws-wiz-img + ds=i
               (Images), gws-wiz-news + ds=n (News), gws-wiz-modeless-video
               + ds=v (Videos), gws-wiz-modeless-shopping + ds=sh (Shopping)
      an empty q with gs_pcrt=2 and nolsbt=1 is the box before anyone types:
      the trending searches (a random ten of the day's list per call)
      client=gws-wiz-serp with an empty q and pq=<the page's query>: the box
      of a result page, "Related to recent searches"
      client=chrome: what the browser's address bar asks; the only answer
      that carries a relevance score per suggestion, and up to 15 rows, some
      of which the box does not show
  www.youtube.com/complete/search  the YouTube box
      ?ds=yt&hl&gl&client=youtube&gs_ri=youtube&h=180&w=320&ytvs=1&gs_id=<n>&q=<text>&cp=<caret>
  www.google.com/s?tbm=map&suggest=p   the Maps box
      &q=<text>&ech=<length>&pb=<the map's viewport and what to return>
      `pb` is required (without it: HTTP 500); the viewport in it decides
      which places come back. `gl` does not: it only changes how an address
      is written. So a call without a location opens the map on the largest
      city of the country asked for (country_centres.py).

The page also sends ids of its own (`psi`, `ofp`, an event id inside `pb`,
YouTube's visitor id header); each call answers the same without them, so
they are left out. The query is 100 characters at most (101: HTTP 400).

One thing in an answer follows the address a call leaves from, not `gl`: the
web box (and the address bar) mixes in rows for places near it ("best
restaurants texas" from a US server, "best restaurants berlin" from a German
one). parsers.py leaves them out; the other boxes, the related and the
trending searches have none (2026-11-30).

Google sets a cookie (NID) on every answer; it is thrown away after each
call, so one caller's typing never colours the next caller's answer.

Failure taxonomy (scraper_errors, mapped to HTTP by route_glue):
  GoogleAutocompleteUpstreamError  transport failure / 5xx / unexpected body   retryable
  GoogleAutocompleteBlocked        403 / 429 / a redirect to the check page /
                                   a page where suggestions were expected       retryable
  GoogleAutocompleteBadRequest     the site rejected the query (400)           never retried
"""
import threading
from urllib.parse import quote, quote_plus, urlencode

import config
import egress
from google_autocomplete import parsers
from google_autocomplete.country_centres import COUNTRY_CENTRES
from google_autocomplete.refs import SITE, SOURCES, YOUTUBE
from scraper_errors import BadRequest, Blocked, UpstreamError
from scraper_utils import retry, sessions

IMPERSONATE = "chrome"
TIMEOUT = 12                    # seconds; a call answers in 0.2 to 0.9 s

COMPLETE = SITE + "/complete/s"
YOUTUBE_COMPLETE = YOUTUBE + "/complete/search"
MAPS_SUGGEST = SITE + "/s"

ADDRESS_BAR_CLIENT = "chrome"
RESULTS_PAGE_CLIENT = "gws-wiz-serp"

# What the browser itself puts on a script's same-site request, in place of
# the navigation headers a curl session sends by default.
_SCRIPT_REQUEST = {
    "accept": "*/*",
    "priority": "u=1, i",
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
    "sec-fetch-user": None,
    "upgrade-insecure-requests": None,
}
# One dict per kind of call, the values as the page sent them.
HOME_BOX_HEADERS = {**_SCRIPT_REQUEST, "referer": SITE + "/", "downlink": "1.55", "rtt": "100",
                    "sec-ch-prefers-color-scheme": "light", "x-sg-e": "2,isrpe=0,hcs=0"}        # web, images, trending, relevance
RESULTS_BOX_HEADERS = {**_SCRIPT_REQUEST, "referer": SITE + "/", "downlink": "1.65", "rtt": "100",
                       "sec-ch-prefers-color-scheme": "light", "x-sg-e": "2,isrpe=1,hcs=1"}     # related, videos, shopping
NEWS_BOX_HEADERS = {**_SCRIPT_REQUEST, "referer": SITE + "/", "downlink": "1.5", "rtt": "0",
                    "sec-ch-prefers-color-scheme": "light", "x-sg-e": "2,isrpe=1,hcs=0"}
YOUTUBE_BOX_HEADERS = {**_SCRIPT_REQUEST, "referer": YOUTUBE + "/", "device-memory": "32", "sec-ch-dpr": "1",
                       "sec-ch-viewport-width": "1366"}
MAPS_BOX_HEADERS = {**_SCRIPT_REQUEST, "referer": SITE + "/", "downlink": "1.5", "rtt": "100",
                    "x-maps-diversion-context-bin": "CAE="}
_SOURCE_HEADERS = {"web": HOME_BOX_HEADERS, "images": HOME_BOX_HEADERS, "news": NEWS_BOX_HEADERS,
                   "videos": RESULTS_BOX_HEADERS, "shopping": RESULTS_BOX_HEADERS}

# The Maps box's `pb`, as its page sent it on 2026-11-27 minus the page's own
# event id: the length of the text, the viewport (the altitude the map is
# seen from in metres, the longitude and latitude of its centre, the window
# in pixels, the field of view in degrees: the map shown is 0.23 x the
# altitude from top to bottom), then the long list of what the answer may
# carry.
MAPS_VIEWPORT = "!2i{length}!4m12!1m3!1d{altitude}!2d{longitude}!3d{latitude}!2m3!1f0!2f0!3f0!3m2!1i1366!2i900!4f13.1"
MAPS_ANSWER_SPEC = (
    "!7i20!10b1!12m26!1m5!18b1!30b1!31m1!1b1!34e1!2m4!5m1!6e2!20e3!39b1!10b1!12b1!13b1!16b1!17m1!3e1!20m4!5e2!6b1"
    "!8b1!14b1!46m1!1b0!96b1!99b1!19m4!2m3!1i360!2i120!4i8!20m57!2m2!1i203!2i100!3m2!2i4!5b1!6m6!1m2!1i86!2i86!1m2"
    "!1i408!2i240!7m33!1m3!1e1!2b0!3e3!1m3!1e2!2b1!3e2!1m3!1e2!2b0!3e3!1m3!1e8!2b0!3e3!1m3!1e10!2b0!3e3!1m3!1e10"
    "!2b1!3e2!1m3!1e10!2b0!3e4!1m3!1e9!2b1!3e2!2b1!9b0!15m8!1m7!1m2!1m1!1e2!2m2!1i195!2i195!3i20!23m2!4b1!10b1"
    "!24m110!1m27!13m9!2b1!3b1!4b1!6i1!8b1!9b1!14b1!20b1!25b1!18m16!3b1!4b1!5b1!6b1!9b1!13b1!14b1!17b1!20b1!21b1"
    "!22b1!32b1!33m1!1b1!34b1!36e2!10m1!8e3!11m1!3e1!17b1!20m2!1e3!1e6!24b1!25b1!26b1!27b1!29b1!30m1!2b1!36b1!37b1"
    "!39m3!2m2!2i1!3i1!43b1!52b1!54m1!1b1!55b1!56m1!1b1!61m2!1m1!1e1!65m5!3m4!1m3!1m2!1i224!2i298!72m22!1m8!2b1"
    "!5b1!7b1!12m4!1b1!2b1!4m1!1e1!4b1!8m10!1m6!4m1!1e1!4m1!1e3!4m1!1e4"
    "!3sother_user_google_review_posts__and__hotel_and_vr_partner_review_posts!6m1!1e1!9b1!89b1!90m2!1m1!1e2!98m4"
    "!1b1!2b1!3b1!6b0!103b1!113b1!114m3!1b1!2m1!1b1!117b1!122m1!1b1!126b1!127b1!128m1!1b1!26m4!2m3!1i80!2i92!4i8"
    "!34m19!2b1!3b1!4b1!6b1!8m6!1b1!3b1!4b1!5b1!6b1!7b1!9b1!12b1!14b1!20b1!23b1!25b1!26b1!31b1!37m1!1e81!47m0"
    "!49m10!3b1!6m2!1b1!2b1!7m2!1e3!2b1!8b1!9b1!10e2!61b1!67m5!7b1!10b1!14b1!15m1!1b0!69i805!77b1")
# What the Maps page opens a city at (zoom 12): 30 km of map from top to bottom. A wider view of a country brings
# fewer of its places, not more (notes/config/google_autocomplete.md).
MAPS_CITY_ALTITUDE = 131378.7138227489


class GoogleAutocompleteUpstreamError(UpstreamError):
    """Transport failure, 5xx or an unexpected payload — retryable."""


class GoogleAutocompleteBlocked(GoogleAutocompleteUpstreamError, Blocked):
    """403 / 429, a redirect to the check page, or a page where suggestions
    were expected — retryable."""


class GoogleAutocompleteBadRequest(BadRequest):
    """The site rejected the query (HTTP 400) — never retried."""


# ---- sessions ------------------------------------------------------------------------

# One curl session per request thread (a curl handle must not be shared
# across threads). The calls are stateless: no cookie or token is carried.
_local = threading.local()


def _session():
    return sessions.thread_session(
        _local, lambda: egress.exit_session(config.GOOGLE_AUTOCOMPLETE_EXIT, impersonate=IMPERSONATE))


def _drop_session():
    """Close the thread's session so the retry rides a fresh connection / exit."""
    sessions.drop(_local)


def _retrying(fn):
    """fn() under the shared retry policy: only GoogleAutocompleteUpstreamError
    (Blocked included) is retried; BadRequest surfaces at once."""
    return retry.run(fn, config, GoogleAutocompleteUpstreamError, lambda e: _drop_session())


def _forget_cookies(sess):
    """Throw away what the answer set (NID): the next call is a fresh visitor again."""
    try:
        sess.cookies.clear()
    except Exception:
        pass


# ---- one request ---------------------------------------------------------------------

def _classify(resp, label):
    """A 200 passes. 400 -> BadRequest; 403 / 429 and a redirect (the site
    sends a refused visitor to its check page) -> Blocked; anything else ->
    upstream error."""
    status = resp.status_code
    if status == 200:
        return
    if status == 400:
        raise GoogleAutocompleteBadRequest(f"Google refused {label} (the query is 100 characters at most)")
    if status in (403, 429) or 300 <= status < 400:
        raise GoogleAutocompleteBlocked(f"HTTP {status} for {label}")
    raise GoogleAutocompleteUpstreamError(f"HTTP {status} for {label}")


def _get(url, headers, label):
    """GET -> the decoded suggestion answer."""
    def once():
        sess = _session()
        try:
            resp = sess.get(url, headers=headers, timeout=TIMEOUT, allow_redirects=False)
        except Exception as e:
            raise GoogleAutocompleteUpstreamError(f"request failed for {label}: {type(e).__name__}: {e}")
        finally:
            _forget_cookies(sess)
        _classify(resp, label)
        try:
            return parsers.unwrap(resp.text)
        except parsers.NotSuggestions as e:
            raise GoogleAutocompleteBlocked(f"{label}: {e}")
    return _retrying(once)


def _link(base, params):
    """The link with its params in the given order, a space as %20 (as the
    page writes it); a param whose value is None is written bare (`q&cp=0`)."""
    parts = []
    for name, value in params:
        parts.append(name if value is None else f"{name}={quote(str(value), safe='')}")
    return f"{base}?{'&'.join(parts)}"


# ---- language ------------------------------------------------------------------------

def language_of(country):
    """The main language tag of a country ("de-DE" for DE, "pt-BR" for BR):
    the first of the list a browser in that country announces. The trending
    searches only answer in it (gl=de with hl=en is an empty list)."""
    return egress.accept_language(country=country.lower()).split(",")[0].split(";")[0].strip()


# ---- the search boxes ----------------------------------------------------------------

def fetch_suggestions(query, source, country, language, cursor):
    """What the box of `source` suggests for the text, the caret at `cursor`."""
    spec = SOURCES[source]
    gl = country.lower()
    if source == "youtube":
        params = [("ds", "yt"), ("hl", language), ("gl", gl), ("client", spec["client"]), ("gs_ri", "youtube"),
                  ("h", 180), ("w", 320), ("ytvs", 1), ("gs_id", len(query)), ("q", query), ("cp", cursor)]
        return _get(_link(YOUTUBE_COMPLETE, params), YOUTUBE_BOX_HEADERS, f"youtube suggestions {query!r}")
    params = [("q", query), ("cp", cursor), ("client", spec["client"]), ("xssi", "t"), ("gs_pcrt", "undefined")]
    params += list(spec["params"].items())
    params += [("hl", language), ("gl", gl), ("authuser", 0), ("dpr", 1)]
    return _get(_link(COMPLETE, params), _SOURCE_HEADERS[source], f"{source} suggestions {query!r}")


def fetch_address_bar(query, source, country, language, cursor):
    """What the browser's address bar lists for the same text: the only answer
    with a relevance score per suggestion, and with searches the box does not
    show. None for a source it answers no rows for (videos)."""
    ds = SOURCES[source]["address_bar_ds"]
    if ds is None:
        return None
    params = [("q", query), ("cp", cursor), ("client", ADDRESS_BAR_CLIENT), ("xssi", "t")]
    if ds:
        params.append(("ds", ds))
    params += [("hl", language), ("gl", country.lower()), ("authuser", 0), ("dpr", 1)]
    return _get(_link(COMPLETE, params), HOME_BOX_HEADERS, f"address bar {query!r}")


def fetch_trending(country, language):
    """The home page's box before anyone types: ten trending searches of the
    country, another ten on the next call. Now and then the list is empty."""
    params = [("q", None), ("cp", 0), ("client", SOURCES["web"]["client"]), ("xssi", "t"), ("gs_pcrt", 2),
              ("hl", language), ("gl", country.lower()), ("authuser", 0), ("dpr", 1), ("nolsbt", 1)]
    return _get(_link(COMPLETE, params), HOME_BOX_HEADERS, f"trending searches {country}")


def fetch_related(query, country, language):
    """The box of the result page of `query`, before anyone types in it:
    the searches related to it, then trending ones to fill the list."""
    params = [("q", None), ("cp", 0), ("client", RESULTS_PAGE_CLIENT), ("xssi", "t"), ("gs_pcrt", 2),
              ("hl", language), ("gl", country.lower()), ("authuser", 0), ("pq", query), ("dpr", 1), ("nolsbt", 1)]
    return _get(_link(COMPLETE, params), RESULTS_BOX_HEADERS, f"related searches {query!r}")


# ---- the Maps box --------------------------------------------------------------------

def maps_pb(length, latitude, longitude, altitude=MAPS_CITY_ALTITUDE):
    return MAPS_VIEWPORT.format(length=length, altitude=altitude, longitude=longitude, latitude=latitude) + MAPS_ANSWER_SPEC


def fetch_places(query, country, language, latitude=None, longitude=None):
    """What the Maps box suggests for the text, the map open on the position,
    or on the country's largest city without one (a city-wide view)."""
    if latitude is None or longitude is None:
        latitude, longitude = COUNTRY_CENTRES[country.upper()]
    head = urlencode([("tbm", "map"), ("gs_ri", "maps"), ("suggest", "p"), ("authuser", 0), ("hl", language),
                      ("gl", country.lower()), ("q", query), ("ech", len(query))], quote_via=quote_plus)
    link = f"{MAPS_SUGGEST}?{head}&pb={maps_pb(len(query), latitude, longitude)}"
    return _get(link, MAPS_BOX_HEADERS, f"place suggestions {query!r}")
