"""Offline tests for the /google-autocomplete/* request schemas and the
resolvers in refs.py.

    python -m pytest google_autocomplete/test_schemas.py -q
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from google_autocomplete import refs, schemas  # noqa: E402
from schema_fields import load_query  # noqa: E402

ALL = [schemas.SuggestionsSchema, schemas.KeywordsSchema, schemas.TrendingSchema, schemas.RelatedSchema,
       schemas.PlacesSchema]


def ok(schema, query):
    data, error = load_query(schema, query)
    assert error is None, error
    return data


def errors(schema, query):
    data, error = load_query(schema, query)
    assert data is None, data
    return error["errors"]


# ---- refs ----------------------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    ("40.7128,-74.0060", (40.7128, -74.006)),
    (" 40.7128 , -74.0060 ", (40.7128, -74.006)),
    ("48,2", (48.0, 2.0)),
    ("40.7128%2C-74.0060", (40.7128, -74.006)),
    ("https://www.google.com/maps/@40.7128,-74.006,12z", (40.7128, -74.006)),
    ("https://www.google.com/maps/place/Eiffel+Tower/@48.8583701,2.2944813,17z/data=!3m1", (48.8583701, 2.2944813)),
    ("google.co.uk/maps/@51.5072,-0.1276,11z", (51.5072, -0.1276)),
    ("https://maps.google.com/maps/@-33.8688,151.2093,12z", (-33.8688, 151.2093)),
])
def test_resolve_location(value, expected):
    assert refs.resolve_location(value) == expected


@pytest.mark.parametrize("value", [
    "", "new york", "40.7128", "40.7128;-74.0060", "91,10", "10,181", "https://www.google.com/maps/place/Eiffel+Tower",
    "https://example.com/maps/@40.7128,-74.006,12z", "https://www.bing.com/maps?cp=40.7~-74.0", "a,b",
])
def test_resolve_location_rejects(value):
    with pytest.raises(ValueError) as e:
        refs.resolve_location(value)
    assert "latitude" in str(e.value) and not str(e.value).startswith("location")      # the field's name is put in front of it


def test_place_id_of():
    assert refs.place_id_of("0x89c259001b6a04eb:0x870c3aa920a4c3bc") == "ChIJ6wRqGwBZwokRvMOkIKk6DIc"
    assert refs.place_id_of("0x390cfd49a8724e2d:0x677012b3aea8ac2") == "ChIJLU5yqEn9DDkRworqOisBdwY"
    for junk in (None, "", "ChIJ", "0x12", "0xzz:0x1"):
        assert refs.place_id_of(junk) is None


def test_links():
    assert refs.result_link("web", "coffee & tea") == "https://www.google.com/search?q=coffee+%26+tea"
    assert refs.result_link("images", "coffee") == "https://www.google.com/search?q=coffee&udm=2"
    assert refs.result_link("news", "coffee") == "https://www.google.com/search?q=coffee&tbm=nws"
    assert refs.result_link("videos", "coffee") == "https://www.google.com/search?q=coffee&udm=7"
    assert refs.result_link("shopping", "coffee") == "https://www.google.com/search?q=coffee&udm=28"
    assert refs.result_link("youtube", "coffee shop") == "https://www.youtube.com/results?search_query=coffee+shop"
    assert refs.result_link("web", None) is None
    assert refs.place_link(None, "pizza") == "https://www.google.com/maps/search/?api=1&query=pizza"
    assert refs.place_link("ChIJx", "Joe's") == "https://www.google.com/maps/search/?api=1&query=Joe%27s&query_place_id=ChIJx"


def test_lookups():
    assert refs.lookups("coffee", [])[0] == ("seed", None, "coffee")
    alphabet = refs.lookups("coffee", ["alphabet"])
    assert len(alphabet) == 27 and alphabet[1] == ("alphabet", "a", "coffee a") and alphabet[-1][2] == "coffee z"
    assert refs.lookups("coffee", ["questions"])[2] == ("questions", "how", "how coffee")
    assert ("comparisons", "vs", "coffee vs") in refs.lookups("coffee", ["comparisons"])
    assert ("numbers", "0", "coffee 0") in refs.lookups("coffee", ["numbers"])
    everything = refs.lookups("coffee", list(refs.EXPANSIONS))
    assert len(everything) == 1 + 26 + 10 + 12 + 7 + 5
    longest = "x" * refs.MAX_KEYWORD_QUERY_LENGTH
    assert max(len(text) for _, _, text in refs.lookups(longest, list(refs.EXPANSIONS))) == refs.MAX_QUERY_LENGTH


def test_every_source_has_its_client():
    assert list(refs.SOURCES) == ["web", "images", "news", "videos", "shopping", "youtube"]
    assert refs.CURSOR_SOURCES == ("web", "images", "news", "videos")
    assert len({source["client"] for source in refs.SOURCES.values()}) == len(refs.SOURCES)


# ---- search/suggestions --------------------------------------------------------------

def test_suggestions_defaults():
    assert ok(schemas.SuggestionsSchema, {"query": "coffee"}) == {
        "query": "coffee", "source": "web", "country": "US", "language": "en", "cursor": None}


@pytest.mark.parametrize("typed, expected", [
    ("coffee", "coffee"), ("coffee ", "coffee "), ("  coffee   m ", "coffee m "), ("coffee\t", "coffee "),
    ("how  to", "how to"), ("कॉफी", "कॉफी"), ("x" * 100, "x" * 100), ("x" * 99 + " ", "x" * 99 + " "),
])
def test_the_query_is_kept_as_typed(typed, expected):
    assert ok(schemas.SuggestionsSchema, {"query": typed})["query"] == expected


@pytest.mark.parametrize("typed, fragment", [
    ("", "empty"), ("   ", "empty"), ("x" * 101, "maximum length 100"), ("x" * 100 + " ", "maximum length 100"),
])
def test_the_query_is_refused(typed, fragment):
    assert fragment in errors(schemas.SuggestionsSchema, {"query": typed})["query"][0]
    assert "query" in errors(schemas.SuggestionsSchema, {})


def test_suggestions_accepts():
    data = ok(schemas.SuggestionsSchema, {"query": "coffee", "source": "YouTube", "country": "de", "language": "pt-br"})
    assert (data["source"], data["country"], data["language"]) == ("youtube", "DE", "pt-BR")
    for source in refs.SOURCES:
        assert ok(schemas.SuggestionsSchema, {"query": "coffee", "source": source})["source"] == source
    assert ok(schemas.SuggestionsSchema, {"query": "coffee", "cursor": "0"})["cursor"] == 0
    assert ok(schemas.SuggestionsSchema, {"query": "coffee", "cursor": "6", "source": "videos"})["cursor"] == 6


@pytest.mark.parametrize("query, field, fragment", [
    ({"query": "coffee", "source": "bing"}, "source", "Must be one of: web, images, news, videos, shopping, youtube."),
    ({"query": "coffee", "country": "zz"}, "country", "ISO country code"),
    ({"query": "coffee", "country": "uk"}, "country", "ISO country code"),
    ({"query": "coffee", "language": "xx"}, "language", "ISO 639-1"),
    ({"query": "coffee", "cursor": "7"}, "cursor", "Past the end of the query."),
    ({"query": "coffee", "cursor": "-1"}, "cursor", "greater than or equal to 0"),
    ({"query": "coffee", "cursor": "x"}, "cursor", "Not a valid integer."),
    ({"query": "coffee", "cursor": "0", "source": "youtube"}, "cursor", "cursor works with: web, images, news, videos."),
    ({"query": "coffee", "cursor": "0", "source": "shopping"}, "cursor", "shopping box answers the same"),
    ({"query": "coffee", "client": "chrome"}, "client", "Unknown field."),
    ({"query": "coffee", "limit": "5"}, "limit", "Unknown field."),
])
def test_suggestions_rejects(query, field, fragment):
    assert fragment in errors(schemas.SuggestionsSchema, query)[field][0]


# ---- keywords/suggestions ------------------------------------------------------------

def test_keywords():
    assert ok(schemas.KeywordsSchema, {"query": " coffee "}) == {
        "query": "coffee", "expand": None, "source": "web", "country": "US", "language": "en"}
    data = ok(schemas.KeywordsSchema, {"query": "coffee", "expand": "Questions, alphabet,questions"})
    assert data["expand"] == ["questions", "alphabet"]
    assert ok(schemas.KeywordsSchema, {"query": "coffee", "expand": ",".join(refs.EXPANSIONS)})["expand"] == list(refs.EXPANSIONS)
    assert ok(schemas.KeywordsSchema, {"query": "x" * refs.MAX_KEYWORD_QUERY_LENGTH})["query"]


@pytest.mark.parametrize("query, field, fragment", [
    ({}, "query", "required"),
    ({"query": "x" * (refs.MAX_KEYWORD_QUERY_LENGTH + 1)}, "query", "Length must be between 1 and"),
    ({"query": "coffee", "expand": "letters"}, "expand", "'letters' is not one of: alphabet, numbers, questions"),
    ({"query": "coffee", "source": "maps"}, "source", "Must be one of"),
    ({"query": "coffee", "cursor": "0"}, "cursor", "Unknown field."),
])
def test_keywords_rejects(query, field, fragment):
    assert fragment in errors(schemas.KeywordsSchema, query)[field][0]


# ---- search/trending, search/related, places/suggestions -----------------------------

def test_trending():
    assert ok(schemas.TrendingSchema, {}) == {"country": "US", "language": None, "limit": 20}
    assert ok(schemas.TrendingSchema, {"country": "br", "language": "pt-BR", "limit": "50"}) == {
        "country": "BR", "language": "pt-BR", "limit": 50}
    assert "limit" in errors(schemas.TrendingSchema, {"limit": "51"})
    assert "limit" in errors(schemas.TrendingSchema, {"limit": "0"})
    assert "query" in errors(schemas.TrendingSchema, {"query": "coffee"})


def test_related():
    assert ok(schemas.RelatedSchema, {"query": " iphone  17 "}) == {"query": "iphone 17", "country": "US", "language": "en"}
    assert "query" in errors(schemas.RelatedSchema, {})
    assert "query" in errors(schemas.RelatedSchema, {"query": "x" * 101})


def test_places():
    assert ok(schemas.PlacesSchema, {"query": "pizza"}) == {
        "query": "pizza", "location": None, "country": "US", "language": "en"}
    data = ok(schemas.PlacesSchema, {"query": "pizza", "location": "40.7128,-74.0060", "country": "fr", "language": "fr"})
    assert data["location"] == (40.7128, -74.006) and data["country"] == "FR"
    link = ok(schemas.PlacesSchema, {"query": "pizza", "location": "https://www.google.com/maps/@48.8566,2.3522,12z"})
    assert link["location"] == (48.8566, 2.3522)
    assert "a latitude and a longitude" in errors(schemas.PlacesSchema, {"query": "pizza", "location": "paris"})["location"][0]
    assert "latitude" in errors(schemas.PlacesSchema, {"query": "pizza", "latitude": "1"})


# ---- empty params (a form that sends every field) ------------------------------------

@pytest.mark.parametrize("schema_cls", ALL, ids=lambda c: c.__name__)
def test_an_empty_optional_param_is_the_absent_param(schema_cls):
    fields = {field.data_key or name: field for name, field in schema_cls().fields.items()}
    base = {key: "coffee" for key, field in fields.items() if field.required}
    expected, error = load_query(schema_cls, base)
    assert error is None
    for key, field in fields.items():
        data, error = load_query(schema_cls, dict(base, **{key: ""}))      # raises (= a 500) on a crash
        if field.required:
            assert data is None and key in error["errors"]
        else:
            assert error is None and data == expected, key
    everything = {key: "  " for key in fields if key not in base}
    assert load_query(schema_cls, dict(base, **everything)) == (expected, None)


@pytest.mark.parametrize("schema_cls", ALL, ids=lambda c: c.__name__)
def test_every_field_says_what_it_is(schema_cls):
    for name, field in schema_cls().fields.items():
        assert len(field.metadata.get("description") or "") > 20, name
