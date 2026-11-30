"""The choice tables, link builders and the `location` resolver for
/google-autocomplete/*.

Sources (the search boxes Google's own pages have; each sends the
suggestion call with a `client` of its own, read from the pages on
2026-11-27):

  source     page it is the box of                  client                      extra
  web        www.google.com                         gws-wiz                     -
  images     www.google.com/imghp                   img                         gs_ri=gws-wiz-img, ds=i
  news       the News tab of a result page          gws-wiz-news                ds=n
  videos     the Videos tab                         gws-wiz-modeless-video      ds=v
  shopping   the Shopping tab                       gws-wiz-modeless-shopping   ds=sh
  youtube    www.youtube.com                        youtube                     ds=yt (its own host)

The data source (`ds`) only answers with its own client: ds=n or ds=v next
to client=gws-wiz is HTTP 400.

`cursor` (where the caret is in the text, the page's `cp`) changes the
answer for web, images, news and videos: 0 puts words in front of the
text, a position inside it fills that gap. Shopping and YouTube answer the
same for every position, so a cursor is refused there.

Keyword expansions: the query asked once more per modifier, the way a
person types on ("coffee a", "coffee b", ... "how coffee", "coffee vs").

`location` is ONE param: "lat,lng" OR a Google Maps link that carries a
map position (.../@40.7128,-74.006,12z). The resolver raises ValueError
with a user-facing message (RefField turns it into a 400).
"""
import base64
import re
import string
import struct
from urllib.parse import quote_plus, unquote

SITE = "https://www.google.com"
YOUTUBE = "https://www.youtube.com"

MAX_QUERY_LENGTH = 100      # 100 characters answer 200, 101 answer HTTP 400 (bisected 2026-11-27: ASCII, accents, Devanagari)

# source -> the params its page sends besides q / cp / hl / gl, whether the cursor changes its answer, the
# `ds` the address bar's call takes for it (None: that call answers no rows for it) and its result page.
SOURCES = {
    "web": {"client": "gws-wiz", "params": {}, "has_cursor": True, "address_bar_ds": "",
            "results": SITE + "/search?q={q}"},
    "images": {"client": "img", "params": {"gs_ri": "gws-wiz-img", "ds": "i"}, "has_cursor": True, "address_bar_ds": "i",
               "results": SITE + "/search?q={q}&udm=2"},
    "news": {"client": "gws-wiz-news", "params": {"ds": "n"}, "has_cursor": True, "address_bar_ds": "n",
             "results": SITE + "/search?q={q}&tbm=nws"},
    "videos": {"client": "gws-wiz-modeless-video", "params": {"ds": "v"}, "has_cursor": True, "address_bar_ds": None,
               "results": SITE + "/search?q={q}&udm=7"},
    "shopping": {"client": "gws-wiz-modeless-shopping", "params": {"ds": "sh"}, "has_cursor": False, "address_bar_ds": "sh",
                 "results": SITE + "/search?q={q}&udm=28"},
    "youtube": {"client": "youtube", "params": {}, "has_cursor": False, "address_bar_ds": "yt",
                "results": YOUTUBE + "/results?search_query={q}"},
}
DEFAULT_SOURCE = "web"
CURSOR_SOURCES = tuple(name for name, source in SOURCES.items() if source["has_cursor"])

# expansion -> (where the modifier goes, the modifiers)
EXPANSIONS = {
    "alphabet": ("after", tuple(string.ascii_lowercase)),
    "numbers": ("after", tuple(string.digits)),
    "questions": ("before", ("what", "how", "why", "when", "where", "who", "which", "can", "are", "is", "does", "will")),
    "prepositions": ("after", ("for", "with", "without", "to", "near", "in", "like")),
    "comparisons": ("after", ("vs", "versus", "or", "and", "alternative")),
}
DEFAULT_EXPANSIONS = ("alphabet",)
LONGEST_MODIFIER = max(len(m) for _, modifiers in EXPANSIONS.values() for m in modifiers)
MAX_KEYWORD_QUERY_LENGTH = MAX_QUERY_LENGTH - LONGEST_MODIFIER - 1      # the modifier and its space still fit in 100


def result_link(source, text):
    """The result page a suggestion leads to on its source."""
    if not text:
        return None
    return SOURCES[source]["results"].format(q=quote_plus(text))


def lookups(query, expansions):
    """The queries one expansion run asks, in order: the query itself, then
    one per modifier -> [(expansion, modifier, lookup query)]. The query
    itself has expansion "seed" and no modifier."""
    out = [("seed", None, query)]
    for name in expansions:
        where, modifiers = EXPANSIONS[name]
        for modifier in modifiers:
            out.append((name, modifier, f"{query} {modifier}" if where == "after" else f"{modifier} {query}"))
    return out


# ---- location ------------------------------------------------------------------------

_LAT_LNG_RE = re.compile(r"^\s*(-?\d{1,3}(?:\.\d+)?)\s*,\s*(-?\d{1,3}(?:\.\d+)?)\s*$")
_MAP_POSITION_RE = re.compile(r"@(-?\d{1,3}(?:\.\d+)?),(-?\d{1,3}(?:\.\d+)?)")
_MAPS_LINK_RE = re.compile(r"^(?:https?:)?(?://)?(?:www\.|maps\.)?google\.[a-z.]{2,6}/maps", re.I)
_LOCATION_HELP = ("Give a latitude and a longitude (40.7128,-74.0060) or a Google Maps link that carries a "
                  "map position (https://www.google.com/maps/@40.7128,-74.006,12z).")


def resolve_location(value):
    """'40.7128,-74.0060' or a Google Maps link with @lat,lng -> (latitude,
    longitude) as floats. Raises ValueError for anything else."""
    value = unquote((value or "").strip())
    match = _LAT_LNG_RE.match(value)
    if not match and _MAPS_LINK_RE.match(value):
        match = _MAP_POSITION_RE.search(value)
    if not match:
        raise ValueError(_LOCATION_HELP)
    latitude, longitude = float(match.group(1)), float(match.group(2))
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise ValueError("The latitude is between -90 and 90, the longitude between -180 and 180.")
    return latitude, longitude


# ---- place ids -----------------------------------------------------------------------

_FEATURE_ID_RE = re.compile(r"^0x([0-9a-f]{1,16}):0x([0-9a-f]{1,16})$", re.I)


def place_id_of(feature_id):
    """A Maps feature id ("0x89c259001b6a04eb:0x870c3aa920a4c3bc") -> its
    place id ("ChIJ6wRqGwBZwokRvMOkIKk6DIc"): the two numbers of the feature
    id, packed the way Maps packs them (the place suggestions carry both
    forms, and they agree on every saved answer). None for anything else."""
    match = _FEATURE_ID_RE.match(feature_id or "")
    if not match:
        return None
    packed = (b"\x0a\x12\x09" + struct.pack("<Q", int(match.group(1), 16))
              + b"\x11" + struct.pack("<Q", int(match.group(2), 16)))
    return base64.urlsafe_b64encode(packed).decode().rstrip("=")


def place_link(place_id, text):
    """The Maps page of a place (by its place id), else the Maps search for
    the text."""
    if not text:
        return None
    link = f"{SITE}/maps/search/?api=1&query={quote_plus(text)}"
    return f"{link}&query_place_id={place_id}" if place_id else link
