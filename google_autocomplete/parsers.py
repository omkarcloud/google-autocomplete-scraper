"""Raw suggestion answers -> clean dicts for every /google-autocomplete/* endpoint.

Pure functions, no I/O. Every parser takes the answer as the site sent it
(text, with its guard) or already decoded.

The answers (fixtures captured 2026-11-27, google_autocomplete/fixtures/):

  the search boxes of www.google.com (web, images, news, videos, shopping;
  also the empty box = trending searches, and the box of a result page =
  related searches). The body opens with the guard line )]}' and is
      [[row, ...], {answer-level keys}]
  a row is
      [text, kind, [subtypes], {extra}]
    text      the suggestion; what Google adds to the typed text is in <b>
    kind      46 = an entity (a thing Google knows: a film, a place, a
              product), 0 = everything else (the YouTube box writes 0 for
              its entities too)
    subtypes  Google's own numeric codes for where a suggestion comes from;
              returned as they are. 402 marks a row Google makes from the
              place the CALL comes from ("jobs texas" for a server in the
              US, whatever country is asked); those rows are left out. 882
              is on every prompt for AI Mode and on no other row
    extra     zh  entity title        zi  entity subtitle ("Beverage")
              zs  entity image: a link, or the picture itself as a data: URI
              lm  more entity image links
              zp  {"gs_ssp": token}: a packed record with the entity's
                  Knowledge Graph id and, for a place, its Maps feature id
              zf  33 = a trending search, 112 or 86 = a prompt for AI Mode
                  (then zi is the prompt and zh the search it was made from)
              zl  the group the row belongs to (90000 = related to recent
                  searches, 8 / 90001 = trending searches)
  answer-level keys: `o` the query as Google corrected it (<sc> marks the
  changed word); the rest (`ag` group titles, `by` a list of app
  connectors, `av`, `i`, `k`, `n`, `t`) carries nothing a reader wants.

  www.youtube.com: window.google.ac.h(["query", [[text, 0, [subtypes], {extra}], ...], {...}])
    extra, on a row that is a channel, a show or another thing YouTube
    knows: zao title, zaf the line under it ("@Coffeezilla", "Indian
    television series"), zai picture, zav the channel's id, zae its
    Knowledge Graph id, zaq the page the picture is from

  the address bar's list (what the browser asks as one types there):
      )]}' ["query", [text, ...], [...], [], {"google:suggesttype": ["QUERY", ...],
            "google:suggestrelevance": [...], "google:suggestsubtypes": [[...], ...],
            "google:verbatimrelevance": N, ...}]
    a score per suggestion, and one for the query as typed. Up to 15 rows,
    six or seven of them searches the box does not show. Its kinds: QUERY is
    a search; NAVIGATION is a link ("https://www.facebook.com/") and
    CALCULATOR an answer ("= 4"), which are no searches and are left out.

  the Maps search box: )]}' [["query", [row, ...]], ...]; a row's data is in
  its slot 22 (see parse_places).

Value conventions: text is plain (no tags, no entities); a missing value is
null and its key is always there; `link` not `url`; ids as the site writes
them.
"""
import base64
import html
import json
import re
import unicodedata
import zlib

from google_autocomplete import refs
from scraper_utils.text import plain
from scraper_utils.values import as_dict, as_list, g

GUARD = ")]}'"
_CALLBACK_RE = re.compile(r"^\s*(?:window\.)?[\w.]+\((.*)\)\s*;?\s*$", re.S)
_BOLD_RE = re.compile(r"<b>(.*?)</b>", re.S | re.I)

ENTITY_KIND = 46
TRENDING_FLAG = 33              # zf of a trending search
AI_PROMPT_FLAGS = (112, 86)     # zf of an AI Mode prompt: it carries one or the other
AI_PROMPT_SUBTYPE = 882         # on every AI Mode prompt and on no other row (15 of 15 and 0 of 3,665 saved rows, 2026-11-30)
LOCAL_SUBTYPE = 402             # a row made from the place the call comes from: each carries a location id (67 of 67 saved rows)
RELATED_GROUP = 90000           # zl of "Related to recent searches"
ADDRESS_BAR_SEARCH = "QUERY"    # the one kind of address bar row that is a search

SEARCH_BOX, ADDRESS_BAR = "search_box", "address_bar"       # found_in: the list a suggestion is from

PLACE_KINDS = {0: "place", 1: "station", 2: "query", 3: "chain"}      # slot 3 of a Maps row
NO_RESULT_KIND = 21             # slot 3 of "Add a missing place", the row a text without places gets
LOCATED_TYPES = ("place", "station")
_CATEGORY_PREFIX = "gcid:"


class NotSuggestions(ValueError):
    """The body is not a suggestion answer (a block page, an error page)."""


def unwrap(raw):
    """The answer as data: the text without its )]}' guard or its
    window.google.ac.h(...) wrapper, decoded. Data passes through. Raises
    NotSuggestions when the text is not a suggestion answer."""
    if not isinstance(raw, str):
        return raw
    text = raw.strip()
    if text.startswith(GUARD):
        text = text[len(GUARD):].lstrip()
    elif text[:1] not in "[{":
        match = _CALLBACK_RE.match(text)
        if not match:
            raise NotSuggestions(f"not a suggestion answer: {text[:80]!r}")
        text = match.group(1)
    try:
        return json.loads(text)
    except ValueError:
        raise NotSuggestions(f"not a suggestion answer: {text[:80]!r}")


# ---- the entity token ----------------------------------------------------------------

def _fields(blob):
    """The fields of a packed (protocol buffer) record -> [(number, value)]:
    a number for a varint, bytes for a length-delimited field. Stops at the
    first thing it cannot read."""
    out, i = [], 0
    try:
        while i < len(blob):
            key, shift = 0, 0
            while True:
                byte = blob[i]
                i += 1
                key |= (byte & 0x7F) << shift
                shift += 7
                if not byte & 0x80:
                    break
            number, wire = key >> 3, key & 7
            if wire == 0:
                value, shift = 0, 0
                while True:
                    byte = blob[i]
                    i += 1
                    value |= (byte & 0x7F) << shift
                    shift += 7
                    if not byte & 0x80:
                        break
            elif wire == 2:
                size, shift = 0, 0
                while True:
                    byte = blob[i]
                    i += 1
                    size |= (byte & 0x7F) << shift
                    shift += 7
                    if not byte & 0x80:
                        break
                value = blob[i:i + size]
                i += size
            elif wire == 1:
                value = blob[i:i + 8]
                i += 8
            elif wire == 5:
                value = blob[i:i + 4]
                i += 4
            else:
                break
            out.append((number, value))
    except IndexError:
        pass
    return out


def decode_entity_token(token):
    """An entity's `gs_ssp` token -> {"knowledge_graph_id": "/m/02vqfm" or
    "/g/11l2c_4k65", "feature_id": "0x390c...:0x6770..." for a place}; each
    None when the token does not carry it (or cannot be read)."""
    ids = {"knowledge_graph_id": None, "feature_id": None}
    if not isinstance(token, str) or not token:
        return ids
    try:
        blob = zlib.decompress(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
    except Exception:
        return ids
    for number, value in _fields(blob):
        if not isinstance(value, bytes):
            continue
        text = value.decode("utf-8", "replace")
        if number == 1 and re.match(r"^/[mg]/[\w-]+$", text):
            ids["knowledge_graph_id"] = text
        elif number == 7 and re.match(r"^0x[0-9a-f]+:0x[0-9a-f]+$", text):
            ids["feature_id"] = text
    return ids


# ---- one suggestion row --------------------------------------------------------------

def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _link_or_none(value):
    """An image link; a picture sent as a data: URI is not a link -> None."""
    return value if isinstance(value, str) and value.startswith("http") else None


def text_parts(marked):
    """'coffee<b> near me</b>' -> [{"text": "coffee", "is_completion": False},
    {"text": " near me", "is_completion": True}]: the text in the pieces the
    site marks, a completion being what Google added to the typed text. None
    when the site marked nothing."""
    if not isinstance(marked, str) or "<b>" not in marked.lower():
        return None
    parts, at = [], 0
    for match in _BOLD_RE.finditer(marked):
        parts.append((marked[at:match.start()], False))
        parts.append((match.group(1), True))
        at = match.end()
    parts.append((marked[at:], False))
    out = []
    for piece, is_completion in parts:
        piece = re.sub(r"<[^>]+>", "", piece)
        piece = html.unescape(piece)
        if not piece:
            continue
        if out and out[-1]["is_completion"] == is_completion:
            out[-1]["text"] += piece
        else:
            out.append({"text": piece, "is_completion": is_completion})
    return out or None


_YOUTUBE_ENTITY_KEYS = ("zao", "zaf", "zai", "zav", "zae")


def _entity(extra, with_ids):
    """The thing a row is about. Google's boxes write it as zh / zi / zs / lm
    with the ids packed in zp.gs_ssp; the YouTube box as zao (title), zaf
    (the line under it: a channel's handle, or what the thing is), zai
    (picture), zav (a channel's id) and zae (Knowledge Graph id). `link` is
    the entity's own page where the row names one: a YouTube channel, or a
    place on Maps (by its place id, so only with the ids)."""
    images = [link for link in (_link_or_none(v) for v in as_list(extra.get("lm"))) if link]
    ids = decode_entity_token(g(extra, "zp", "gs_ssp", default=None)) if with_ids else {}
    title = plain(extra.get("zh")) or plain(extra.get("zao"))
    channel_id = extra.get("zav") if isinstance(extra.get("zav"), str) and extra.get("zav") else None
    place_id = refs.place_id_of(ids.get("feature_id"))
    link = None
    if channel_id:
        link = f"{refs.YOUTUBE}/channel/{channel_id}"
    elif place_id and title:
        link = refs.place_link(place_id, title)
    entity = {
        "title": title,
        "subtitle": plain(extra.get("zi")) or plain(extra.get("zaf")),
        "link": link,
        "image": _link_or_none(extra.get("zs")) or _link_or_none(extra.get("zai")) or (images[0] if images else None),
        "images": images,
        "channel_id": channel_id,
    }
    if with_ids:
        direct = extra.get("zae") if isinstance(extra.get("zae"), str) and extra.get("zae") else None
        entity["knowledge_graph_id"] = ids["knowledge_graph_id"] or direct
        entity["feature_id"] = ids["feature_id"]
        entity["place_id"] = place_id
    return entity


def parse_row(row, source=refs.DEFAULT_SOURCE, with_ids=True):
    """One row of a search-box answer -> the suggestion, or None for a row
    without text. `_group`, `_is_trending` and `_is_local` are for the callers
    that pick rows by them; they are removed before an answer leaves."""
    if isinstance(row, str):
        row = [row]
    if not isinstance(row, list) or not row:
        return None
    text = plain(row[0])
    if not text:
        return None
    kind = row[1] if len(row) > 1 and isinstance(row[1], int) and not isinstance(row[1], bool) else 0
    subtypes = [s for s in as_list(row[2] if len(row) > 2 else None) if isinstance(s, int)]
    extra = next((x for x in row[2:] if isinstance(x, dict)), {})
    flag = extra.get("zf")
    is_ai_prompt = flag in AI_PROMPT_FLAGS or AI_PROMPT_SUBTYPE in subtypes
    is_entity = kind == ENTITY_KIND or any(extra.get(key) for key in _YOUTUBE_ENTITY_KEYS)
    related_query = None
    if is_ai_prompt:
        related_query = plain(extra.get("zh"))
        if related_query and related_query.casefold() == text.casefold():
            related_query = None
    return {
        "text": text,
        "type": "entity" if is_entity else "ai_prompt" if is_ai_prompt else "query",
        "link": refs.result_link(source, text),
        "text_parts": text_parts(row[0]),
        "relevance": None,
        "related_query": related_query,
        "subtypes": subtypes,
        "entity": _entity(extra, with_ids) if is_entity else None,
        "_group": extra.get("zl") if isinstance(extra.get("zl"), int) else None,
        "_is_trending": flag == TRENDING_FLAG,
        "_is_local": LOCAL_SUBTYPE in subtypes,
    }


def _numbered(rows):
    """The rows with their position first, the helper keys gone."""
    out = []
    for position, row in enumerate(rows, 1):
        out.append({"position": position, **{k: v for k, v in row.items() if not k.startswith("_")}})
    return out


def _box_rows(raw, source, with_ids):
    """(rows with their helper keys, answer-level keys) of a search-box answer."""
    data = unwrap(raw)
    if not isinstance(data, list) or not data:
        raise NotSuggestions(f"not a suggestion answer: {str(data)[:80]!r}")
    if isinstance(data[0], str):                    # ["query", [rows], {...}]: YouTube, the address bar client
        raw_rows = as_list(data[1] if len(data) > 1 else None)
        meta = next((x for x in data[2:] if isinstance(x, dict)), {})
    else:                                           # [[rows], {...}]
        raw_rows = as_list(data[0])
        meta = as_dict(data[1] if len(data) > 1 else None)
    rows = [row for row in (parse_row(r, source, with_ids) for r in raw_rows) if row]
    return rows, meta


def corrected_query(meta):
    """The query as Google corrected it ("koffee" for "coffee" in the News
    box), from the answer-level `o`; None when it corrected nothing."""
    return plain(as_dict(meta).get("o"))


def parse_suggestions(raw, source=refs.DEFAULT_SOURCE, with_ids=True):
    """A search-box answer (any source) -> {"corrected_query", "suggestions"}.
    The rows Google made from the caller's own address are left out: they say
    where our server is, not what people in the asked country search."""
    rows, meta = _box_rows(raw, source, with_ids)
    return {"corrected_query": corrected_query(meta), "suggestions": _numbered([row for row in rows if not row["_is_local"]])}


def parse_trending_rows(raw, with_ids=True):
    """The empty box's answer -> its trending searches, in the order sent,
    unnumbered (the api merges several answers). The site sends a random ten
    of the day's list on every call."""
    rows, _ = _box_rows(raw, refs.DEFAULT_SOURCE, with_ids)
    return [{k: v for k, v in row.items() if not k.startswith("_")} for row in rows]


def parse_related(raw, with_ids=True):
    """The answer of a result page's box (empty text, the page's query as
    the previous one) -> the "Related to recent searches" rows. The trending
    searches the site fills the list up with are left out."""
    rows, _ = _box_rows(raw, refs.DEFAULT_SOURCE, with_ids)
    grouped = any(row["_group"] is not None for row in rows)
    related = [row for row in rows
               if (row["_group"] == RELATED_GROUP if grouped else True) and not row["_is_trending"]]
    return {"suggestions": _numbered(related)}


_QUOTES = str.maketrans({"\u2019": "'", "\u2018": "'", "\u02bc": "'", "\u00b4": "'", "`": "'", "\u201c": '"', "\u201d": '"'})


def search_key(text):
    """What makes two suggestions the same search: the text whatever its
    case, its spacing and the style of its quotes ("You\u2019re" and "you're").
    A symbol counts: "c++" is not "c", "under $50" not "under 50"."""
    return " ".join(unicodedata.normalize("NFKC", text.translate(_QUOTES)).casefold().split())


def parse_address_bar(raw):
    """The address bar's answer ->
        verbatim_relevance   the score of the query as typed
        by_text              {search_key of a search: its score}
        searches             its searches in the order sent (best score
                             first): [{"text", "relevance", "subtypes"}]
    Only the rows Google labels as searches count: links, calculations and
    any other kind are no keywords. `searches` leaves out the rows made from
    our own address, as the box's list does."""
    data = unwrap(raw)
    if not isinstance(data, list) or len(data) < 2:
        raise NotSuggestions(f"not an address bar answer: {str(data)[:80]!r}")
    meta = next((x for x in data[2:] if isinstance(x, dict)), {})
    kinds = as_list(meta.get("google:suggesttype"))
    scores = as_list(meta.get("google:suggestrelevance"))
    codes = as_list(meta.get("google:suggestsubtypes"))
    by_text, searches = {}, []
    for i, text in enumerate(as_list(data[1])):
        text = plain(text)
        if not text or g(kinds, i, default=None) != ADDRESS_BAR_SEARCH:
            continue
        score = _number(g(scores, i, default=None))
        subtypes = [code for code in as_list(g(codes, i, default=None)) if isinstance(code, int)]
        if score is not None:
            by_text.setdefault(search_key(text), score)
        if LOCAL_SUBTYPE not in subtypes:
            searches.append({"text": text, "relevance": score, "subtypes": subtypes})
    return {"verbatim_relevance": _number(meta.get("google:verbatimrelevance")), "by_text": by_text, "searches": searches}


_LOOKUP_KEYS = ("text", "type", "found_in", "link", "text_parts", "relevance", "related_query", "subtypes", "entity")


def lookup_rows(box_rows, address_bar, source):
    """The suggestions of one lookup. First the search box's rows in the
    order the box shows them, each with the score the address bar gave its
    text (None where the address bar does not list it); then the searches
    only the address bar lists, in its own order. `found_in` names the list.
    The address bar marks no completion and describes no entity.
    `address_bar` is its parsed answer, or None when there is none."""
    address_bar = address_bar or {}
    by_text = address_bar.get("by_text") or {}
    rows, seen = [], set()
    for row in box_rows:
        key = search_key(row["text"])
        seen.add(key)
        rows.append({**row, "found_in": SEARCH_BOX, "relevance": by_text.get(key)})
    for search in address_bar.get("searches") or []:
        key = search_key(search["text"])
        if key in seen:
            continue
        seen.add(key)
        rows.append({"text": search["text"], "type": "query", "found_in": ADDRESS_BAR, "link": refs.result_link(source, search["text"]),
                     "text_parts": None, "relevance": search["relevance"], "related_query": None,
                     "subtypes": search["subtypes"], "entity": None})
    return [{"position": position, **{key: row[key] for key in _LOOKUP_KEYS}} for position, row in enumerate(rows, 1)]


# ---- places --------------------------------------------------------------------------

def parse_place_row(row, with_ids=True):
    """One row of the Maps box. Its data is the list in slot 22:

        [0]      [the full text, ..., the place id behind a "B" at [27]]
        [1]      [name, [[start, end] of the typed text in it]]
        [2]      [the line under the name: the address, or "See locations"]
        [3]      0 a place, 1 a station or stop, 2 a search, 3 a chain,
                 21 "Add a missing place"
        [11]     [_, _, latitude, longitude]
        [13][0]  [feature id, text, _, position, ..., Knowledge Graph id at [10]]
        [24][6]  [image link]            (chains)
        [29]     ["gcid:coffee_shop"]    (searches that are a category)
        [34]     the country code of a place

    -> the suggestion, or None for the "Add a missing place" row. A kind not
    in the list above is a place when it has a position, else a search."""
    slot = g(row, 22, default=None)
    if not isinstance(slot, list):
        return None
    kind = g(slot, 3, default=None)
    if kind == NO_RESULT_KIND:
        return None
    name = plain(g(slot, 1, 0, default=None))
    text = plain(g(slot, 0, 0, default=None)) or name
    if not text:
        return None
    latitude, longitude = _number(g(slot, 11, 2, default=None)), _number(g(slot, 11, 3, default=None))
    kind_name = PLACE_KINDS.get(kind) if isinstance(kind, int) else None
    kind_name = kind_name or ("place" if latitude is not None else "query")
    is_located = kind_name in LOCATED_TYPES
    feature_id = g(slot, 13, 0, 0, default=None) or g(slot, 14, 1, default=None)
    feature_id = feature_id if isinstance(feature_id, str) else None
    token = g(slot, 0, 27, default=None)
    place_id = token[1:].rstrip("=") if isinstance(token, str) and token.startswith("B") and len(token) > 8 else None
    place_id = place_id or refs.place_id_of(feature_id)
    category = next((c for c in as_list(g(slot, 29, default=None)) if isinstance(c, str)), None)
    if category and category.startswith(_CATEGORY_PREFIX):
        category = category[len(_CATEGORY_PREFIX):]
    out = {
        "type": kind_name,
        "name": name or text,
        "address": plain(g(slot, 2, 0, default=None)) if is_located else None,
        "text": text,
        "link": refs.place_link(place_id if is_located and with_ids else None, text),
        "latitude": latitude,
        "longitude": longitude,
        "country_code": g(slot, 34, default=None) if isinstance(g(slot, 34, default=None), str) else None,
        "category": category or None,
        "image": _link_or_none(g(slot, 24, 6, 0, default=None)),
    }
    if with_ids:
        knowledge_graph_id = g(slot, 13, 0, 10, default=None)
        out["place_id"] = place_id
        out["feature_id"] = feature_id
        out["knowledge_graph_id"] = knowledge_graph_id if isinstance(knowledge_graph_id, str) else None
    return out


def parse_places(raw, with_ids=True):
    """The Maps box's answer -> {"suggestions": [...]}; a text Maps knows
    nothing for answers one "Add a missing place" row, which is no row here."""
    data = unwrap(raw)
    rows = g(data, 0, 1, default=None)
    if not isinstance(data, list) or not isinstance(g(data, 0, default=None), list):
        raise NotSuggestions(f"not a place suggestion answer: {str(data)[:80]!r}")
    parsed = [p for p in (parse_place_row(row, with_ids) for row in as_list(rows)) if p]
    return {"suggestions": [{"position": position, **row} for position, row in enumerate(parsed, 1)]}
