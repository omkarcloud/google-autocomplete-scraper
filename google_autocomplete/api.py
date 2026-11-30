"""The /google-autocomplete/* endpoint functions (route_glue's route_table
calls them with the schema's loaded kwargs).

Every endpoint caches its own answer (cache.cached_call, keyed on the
validated params).

A suggestion call takes the site 0.2 to 0.9 s, so the calls of one answer
run side by side on the package's own thread pool (each pool thread keeps
its own curl session):

  search/suggestions    the box's call + the address bar's call
  keywords/suggestions  one such pair per lookup: the query itself, then one
                        per modifier (27 lookups for the alphabet)

The address bar's call brings the relevance scores and the searches only the
address bar lists (found_in = address_bar, after the box's own rows).

search/trending is the one endpoint that takes its time: the empty box
answers a random ten of the day's list and keeps answering the same ten for
most of a second, so its draws are made one after another, a second apart
(20 rows: 2 to 3 calls; 50 rows: 7 to 8).

The address bar's call is extra: where it fails, the box's rows still go out,
with a null relevance, and that answer is cached for minutes instead of hours.
"""
import time
from concurrent.futures import ThreadPoolExecutor
from functools import partial

import config
from cache import cached_call
from google_autocomplete import cache_config as ttl
from google_autocomplete import parsers
from google_autocomplete import refs
from google_autocomplete.fetch import (GoogleAutocompleteUpstreamError, fetch_places, fetch_related,
                                       fetch_address_bar, fetch_suggestions, fetch_trending, language_of)
from scraper_errors import BadRequest
from scraper_utils import fanout

FALLBACK_TRENDING_LANGUAGE = "en"      # Hong Kong's list answers in English only (2026-11-27)

_SOFT_ERRORS = (GoogleAutocompleteUpstreamError, BadRequest, parsers.NotSuggestions)

# The package's own long-lived pool: its threads keep their curl sessions.
_pool = ThreadPoolExecutor(max_workers=config.GOOGLE_AUTOCOMPLETE_WORKERS, thread_name_prefix="google-autocomplete")


def _with_ids():
    return bool(config.GOOGLE_AUTOCOMPLETE_ENTITY_IDS)


def _without(rows, *keys):
    return [{k: v for k, v in row.items() if k not in keys} for row in rows]


# ---- one lookup ----------------------------------------------------------------------

def _suggest_call(query, source, country, language, cursor):
    return partial(fetch_suggestions, query, source, country, language, cursor)


def _has_address_bar(source):
    """Is the address bar asked for this source? Not when the switch is off,
    and not for a source it answers nothing for (videos)."""
    return bool(config.GOOGLE_AUTOCOMPLETE_RELEVANCE) and refs.SOURCES[source]["address_bar_ds"] is not None


def _address_bar_call(query, source, country, language, cursor):
    """The address bar's call as an optional lookup -> its parsed answer, or
    None when it is not asked or failed."""
    def run():
        if not _has_address_bar(source):
            return None
        raw = fetch_address_bar(query, source, country, language, cursor)
        return parsers.parse_address_bar(raw) if raw is not None else None
    return fanout.soft(run, None, _SOFT_ERRORS)


def _lookup(raw, address_bar, source):
    """(the corrected query, the suggestions) of one lookup, both lists merged."""
    parsed = parsers.parse_suggestions(raw, source, _with_ids())
    return parsed["corrected_query"], parsers.lookup_rows(parsed["suggestions"], address_bar, source)


# ---- search/suggestions --------------------------------------------------------------

def _search_suggestions(query, source, country, language, cursor):
    at = len(query) if cursor is None else cursor
    raw, address_bar = fanout.on_pool_caller_first(_pool, [_suggest_call(query, source, country, language, at),
                                                           _address_bar_call(query, source, country, language, at)])
    corrected_query, rows = _lookup(raw, address_bar, source)
    return {
        "query": query,
        "source": source,
        "country": country,
        "language": language,
        "cursor": at if refs.SOURCES[source]["has_cursor"] else None,
        "corrected_query": corrected_query,
        "verbatim_relevance": (address_bar or {}).get("verbatim_relevance"),
        "count": len(rows),
        "suggestions": rows,
    }


def _suggestions_ttl(data, result):
    is_partial = _has_address_bar(data["source"]) and result["verbatim_relevance"] is None
    return ttl.PARTIAL_CACHE if is_partial else ttl.SUGGESTIONS_CACHE


def search_suggestions(**data):
    return cached_call("google_autocomplete.search_suggestions", data, _search_suggestions, _suggestions_ttl)


# ---- keywords/suggestions ------------------------------------------------------------

def _keywords_suggestions(query, expand, source, country, language):
    """(the answer, is it whole: did the address bar answer every lookup)."""
    lookups = refs.lookups(query, expand)
    calls = []
    for _, _, text in lookups:
        calls.append(_suggest_call(text, source, country, language, len(text)))
        calls.append(_address_bar_call(text, source, country, language, len(text)))
    answers = fanout.on_pool(_pool, calls)
    found = [_lookup(answers[2 * i], answers[2 * i + 1], source)[1] for i in range(len(lookups))]
    # A search is listed once. One that the address bar lists for the seed and a box shows for a later lookup is the
    # box's: it is the list people see, and it carries the entity.
    in_a_box = {parsers.search_key(row["text"]) for suggestions in found for row in suggestions
                if row["found_in"] == parsers.SEARCH_BOX}
    rows, seen = [], set()
    for (expansion, modifier, text), suggestions in zip(lookups, found):
        for row in suggestions:
            key = parsers.search_key(row["text"])
            if key in seen or (row["found_in"] == parsers.ADDRESS_BAR and key in in_a_box):
                continue
            seen.add(key)
            rows.append({
                "text": row["text"],
                "type": row["type"],
                "found_in": row["found_in"],
                "link": row["link"],
                "relevance": row["relevance"],
                "expansion": expansion,
                "modifier": modifier,
                "lookup_query": text,
                "lookup_position": row["position"],
                "related_query": row["related_query"],
                "entity": row["entity"],
            })
    is_whole = not _has_address_bar(source) or all(answer is not None for answer in answers[1::2])
    return {
        "query": query,
        "source": source,
        "country": country,
        "language": language,
        "expand": list(expand),
        "lookups_count": len(lookups),
        "count": len(rows),
        "suggestions": rows,
    }, is_whole


def keywords_suggestions(**data):
    data["expand"] = list(data.get("expand") or refs.DEFAULT_EXPANSIONS)
    is_whole = []

    def build(**params):
        answer, whole = _keywords_suggestions(**params)
        is_whole.append(whole)
        return answer

    return cached_call("google_autocomplete.keywords_suggestions", data, build,
                       lambda _, answer: ttl.KEYWORDS_CACHE if all(is_whole) else ttl.PARTIAL_CACHE)


# ---- search/trending -----------------------------------------------------------------

def _merged_trending(country, language, limit):
    """Draws of the empty box merged into one list without repeats, in the
    order they came (the site sends the list unranked): one call, a pause,
    the next, until `limit` rows are in or the calls allowed are used up.
    The pause matters: the site keeps answering the same ten for most of a
    second, so calls sent side by side bring nothing new. Two empty answers
    in a row mean the country has no list in this language. A call that
    fails after rows are in ends the merge with what there is."""
    rows, seen, empty = [], set(), 0
    for call in range(config.GOOGLE_AUTOCOMPLETE_TRENDING_MAX_CALLS):
        if call:
            time.sleep(config.GOOGLE_AUTOCOMPLETE_TRENDING_CALL_GAP)
        try:
            answer = parsers.parse_trending_rows(fetch_trending(country, language), _with_ids())
        except _SOFT_ERRORS:
            if rows:
                break
            raise
        for row in answer:
            if row["text"].casefold() not in seen:
                seen.add(row["text"].casefold())
                rows.append(row)
        empty = 0 if answer else empty + 1
        if len(rows) >= limit or (not rows and empty >= 2):
            break
    return rows[:limit]


def _search_trending(country, language, limit):
    asked = language or language_of(country)
    rows = _merged_trending(country, asked, limit)
    if not rows and not language and asked.split("-")[0] != FALLBACK_TRENDING_LANGUAGE:
        asked = FALLBACK_TRENDING_LANGUAGE
        rows = _merged_trending(country, asked, limit)
    rows = _without(rows, "text_parts", "relevance", "related_query", "subtypes")
    return {
        "country": country,
        "language": asked,
        "count": len(rows),
        "suggestions": rows,
    }


def search_trending(**data):
    return cached_call("google_autocomplete.search_trending", data, _search_trending, ttl.TRENDING_CACHE)


# ---- search/related ------------------------------------------------------------------

def _search_related(query, country, language):
    parsed = parsers.parse_related(fetch_related(query, country, language), _with_ids())
    rows = _without(parsed["suggestions"], "text_parts", "relevance", "related_query", "subtypes")
    return {
        "query": query,
        "country": country,
        "language": language,
        "count": len(rows),
        "suggestions": rows,
    }


def search_related(**data):
    return cached_call("google_autocomplete.search_related", data, _search_related, ttl.RELATED_CACHE)


# ---- places/suggestions --------------------------------------------------------------

def _places_suggestions(query, country, language, latitude, longitude):
    parsed = parsers.parse_places(fetch_places(query, country, language, latitude, longitude), _with_ids())
    return {
        "query": query,
        "location": {"latitude": latitude, "longitude": longitude} if latitude is not None else None,
        "country": country,
        "language": language,
        "count": len(parsed["suggestions"]),
        "suggestions": parsed["suggestions"],
    }


def places_suggestions(query, country, language, location=None):
    latitude, longitude = location if location else (None, None)
    data = {"query": query, "country": country, "language": language, "latitude": latitude, "longitude": longitude}
    return cached_call("google_autocomplete.places_suggestions", data, _places_suggestions, ttl.PLACES_CACHE)
