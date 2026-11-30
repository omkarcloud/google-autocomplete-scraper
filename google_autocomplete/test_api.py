"""Offline tests for the /google-autocomplete/* endpoint functions: how the
answers of several calls become one. No network: the fetch functions are
replaced by ones that answer from fixtures/.

    python -m pytest google_autocomplete/test_api.py -q
"""
import os
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
from google_autocomplete import api, fetch, parsers  # noqa: E402
from google_autocomplete import cache_config as ttl  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")

SUGGESTIONS_ANSWER = ["query", "source", "country", "language", "cursor", "corrected_query", "verbatim_relevance", "count",
                      "suggestions"]
KEYWORD_ROW = ["text", "type", "found_in", "link", "relevance", "expansion", "modifier", "lookup_query", "lookup_position",
               "related_query", "entity"]
SHORT_ROW = ["text", "type", "link", "entity"]


def data(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as f:
        return parsers.unwrap(f.read())


def box(*texts):
    """A search-box answer with these suggestions."""
    return [[[text, 0, [512]] for text in texts], {}]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def no_network(*args, **kwargs):
        raise AssertionError("a test reached the network")
    for name in ("fetch_suggestions", "fetch_address_bar", "fetch_trending", "fetch_related", "fetch_places"):
        monkeypatch.setattr(api, name, no_network)
    monkeypatch.setattr(api.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(config, "GOOGLE_AUTOCOMPLETE_RELEVANCE", True)
    monkeypatch.setattr(config, "GOOGLE_AUTOCOMPLETE_ENTITY_IDS", True)
    # An answer that fails leaves its other calls on the pool. Each test has a pool of its own and waits
    # for it here: run after the test, with the patches gone, such a call would be a real one.
    with ThreadPoolExecutor(max_workers=config.GOOGLE_AUTOCOMPLETE_WORKERS) as pool:
        monkeypatch.setattr(api, "_pool", pool)
        yield


# ---- search/suggestions --------------------------------------------------------------

def test_search_suggestions(monkeypatch):
    asked = {}

    def suggestions(query, source, country, language, cursor):
        asked["box"] = (query, source, country, language, cursor)
        return data("web_coffee.txt")

    def relevance(query, source, country, language, cursor):
        asked["relevance"] = (query, source, country, language, cursor)
        return data("relevance_coffee.txt")

    monkeypatch.setattr(api, "fetch_suggestions", suggestions)
    monkeypatch.setattr(api, "fetch_address_bar", relevance)
    answer = api._search_suggestions("coffee", "web", "US", "en", None)
    assert asked == {"box": ("coffee", "web", "US", "en", 6), "relevance": ("coffee", "web", "US", "en", 6)}
    assert list(answer) == SUGGESTIONS_ANSWER
    assert (answer["cursor"], answer["verbatim_relevance"], answer["count"]) == (6, 1300, 17)
    assert [row["relevance"] for row in answer["suggestions"]][:4] == [1250, 1000, None, 601]
    assert [row["found_in"] for row in answer["suggestions"]] == ["search_box"] * 10 + ["address_bar"] * 7
    assert answer["suggestions"][16]["position"] == 17 and answer["suggestions"][16]["text"] == "coffee cake"


def test_the_cursor_is_passed_on_and_echoed(monkeypatch):
    seen = []
    monkeypatch.setattr(api, "fetch_suggestions", lambda q, s, c, l, cursor: seen.append(cursor) or data("web_coffee_cursor_start.txt"))
    monkeypatch.setattr(api, "fetch_address_bar", lambda q, s, c, l, cursor: seen.append(cursor) or data("relevance_coffee.txt"))
    assert api._search_suggestions("coffee", "web", "US", "en", 0)["cursor"] == 0
    assert seen == [0, 0]


def test_a_box_without_a_cursor_answers_none_for_it(monkeypatch):
    monkeypatch.setattr(api, "fetch_suggestions", lambda *a: data("youtube_coffee.js"))
    monkeypatch.setattr(api, "fetch_address_bar", lambda *a: data("relevance_videos_empty.txt"))
    answer = api._search_suggestions("coffee", "youtube", "US", "en", None)
    assert answer["cursor"] is None and answer["count"] == 14
    assert answer["suggestions"][0]["link"] == "https://www.youtube.com/results?search_query=coffeezilla"


@pytest.mark.parametrize("failure", [fetch.GoogleAutocompleteBlocked("429"), fetch.GoogleAutocompleteUpstreamError("500"),
                                     fetch.GoogleAutocompleteBadRequest("400")])
def test_a_failed_address_bar_call_costs_only_its_own_rows_and_scores(monkeypatch, failure):
    def relevance(*args):
        raise failure
    monkeypatch.setattr(api, "fetch_suggestions", lambda *a: data("web_coffee.txt"))
    monkeypatch.setattr(api, "fetch_address_bar", relevance)
    answer = api._search_suggestions("coffee", "web", "US", "en", None)
    assert answer["count"] == 10 and answer["verbatim_relevance"] is None
    assert all(row["relevance"] is None and row["found_in"] == "search_box" for row in answer["suggestions"])


def stored_for(monkeypatch, call):
    """How long the endpoint keeps the answer of this call."""
    kept = []

    def cached_call(namespace, data, fn, ttl):
        result = fn(**data)
        kept.append(ttl(data, result) if callable(ttl) else ttl)
        return result
    monkeypatch.setattr(api, "cached_call", cached_call)
    call()
    return kept[0]


def test_an_answer_without_the_address_bar_is_kept_for_minutes(monkeypatch):
    def suggest(source="web"):
        return api.search_suggestions(query="coffee", source=source, country="US", language="en", cursor=None)

    def keywords(source="web"):
        return api.keywords_suggestions(query="coffee", expand=["comparisons"], source=source, country="US", language="en")

    def refused(*args):
        raise fetch.GoogleAutocompleteBlocked("429")

    monkeypatch.setattr(api, "fetch_suggestions", lambda *a: data("web_coffee.txt"))
    monkeypatch.setattr(api, "fetch_address_bar", lambda *a: data("relevance_coffee.txt"))
    assert stored_for(monkeypatch, suggest) == ttl.SUGGESTIONS_CACHE
    assert stored_for(monkeypatch, keywords) == ttl.KEYWORDS_CACHE
    monkeypatch.setattr(api, "fetch_address_bar", refused)
    assert stored_for(monkeypatch, suggest) == ttl.PARTIAL_CACHE
    assert stored_for(monkeypatch, keywords) == ttl.PARTIAL_CACHE
    one_fails = iter([data("relevance_coffee.txt")] * 3 + [None] + [data("relevance_coffee.txt")] * 10)
    monkeypatch.setattr(api, "fetch_address_bar", lambda *a: next(one_fails) or refused())
    assert stored_for(monkeypatch, keywords) == ttl.PARTIAL_CACHE
    # a source the address bar answers nothing for, and the switch off: the box alone is the whole answer
    monkeypatch.setattr(api, "fetch_address_bar", refused)
    assert stored_for(monkeypatch, lambda: suggest("videos")) == ttl.SUGGESTIONS_CACHE
    assert stored_for(monkeypatch, lambda: keywords("videos")) == ttl.KEYWORDS_CACHE
    monkeypatch.setattr(config, "GOOGLE_AUTOCOMPLETE_RELEVANCE", False)
    assert stored_for(monkeypatch, suggest) == ttl.SUGGESTIONS_CACHE
    assert stored_for(monkeypatch, keywords) == ttl.KEYWORDS_CACHE


def test_the_relevance_switch(monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_AUTOCOMPLETE_RELEVANCE", False)
    monkeypatch.setattr(api, "fetch_suggestions", lambda *a: data("web_coffee.txt"))
    answer = api._search_suggestions("coffee", "web", "US", "en", None)        # fetch_address_bar would raise
    assert answer["verbatim_relevance"] is None and answer["count"] == 10


def test_the_ids_switch(monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_AUTOCOMPLETE_ENTITY_IDS", False)
    monkeypatch.setattr(api, "fetch_suggestions", lambda *a: data("web_coffee.txt"))
    monkeypatch.setattr(api, "fetch_address_bar", lambda *a: None)
    entity = api._search_suggestions("coffee", "web", "US", "en", None)["suggestions"][2]["entity"]
    assert list(entity) == ["title", "subtitle", "link", "image", "images", "channel_id"]


def test_a_failed_box_call_fails_the_answer(monkeypatch):
    def refused(*args):
        raise fetch.GoogleAutocompleteBlocked("HTTP 429")
    monkeypatch.setattr(api, "fetch_suggestions", refused)
    monkeypatch.setattr(api, "fetch_address_bar", lambda *a: data("relevance_coffee.txt"))
    with pytest.raises(fetch.GoogleAutocompleteBlocked):
        api._search_suggestions("coffee", "web", "US", "en", None)


# ---- keywords/suggestions ------------------------------------------------------------

def test_keywords_merge_every_lookup_once(monkeypatch):
    asked = []

    def suggestions(query, source, country, language, cursor):
        asked.append((query, cursor))
        if query == "tea":
            return box("tea near me", "tea tree oil")
        return box(f"{query}pple", "Tea Near Me", "tea tree oil")

    def relevance(query, source, country, language, cursor):
        return ["", ["tea near me", f"{query}pple", "tea house", "https://www.tea.com/"], [], [],
                {"google:suggesttype": ["QUERY", "QUERY", "QUERY", "NAVIGATION"], "google:suggestrelevance": [900, 600, 550, 500],
                 "google:suggestsubtypes": [[512], [512], [512, 433], None]}]

    monkeypatch.setattr(api, "fetch_suggestions", suggestions)
    monkeypatch.setattr(api, "fetch_address_bar", relevance)
    answer, is_whole = api._keywords_suggestions("tea", ["alphabet"], "web", "GB", "en")
    assert is_whole is True
    assert sorted(asked)[:3] == [("tea", 3), ("tea a", 5), ("tea b", 5)] and len(asked) == 27
    assert {k: v for k, v in answer.items() if k != "suggestions"} == {
        "query": "tea", "source": "web", "country": "GB", "language": "en", "expand": ["alphabet"], "lookups_count": 27,
        "count": 30}
    rows = answer["suggestions"]
    assert all(list(row) == KEYWORD_ROW for row in rows)
    assert rows[0] == {"text": "tea near me", "type": "query", "found_in": "search_box",
                       "link": "https://www.google.com/search?q=tea+near+me", "relevance": 900, "expansion": "seed",
                       "modifier": None, "lookup_query": "tea", "lookup_position": 1, "related_query": None, "entity": None}
    assert rows[1]["text"] == "tea tree oil" and rows[1]["relevance"] is None
    assert rows[2] == {"text": "teapple", "type": "query", "found_in": "address_bar",
                       "link": "https://www.google.com/search?q=teapple", "relevance": 600, "expansion": "seed",
                       "modifier": None, "lookup_query": "tea", "lookup_position": 3, "related_query": None, "entity": None}
    assert (rows[3]["text"], rows[3]["found_in"], rows[3]["lookup_position"]) == ("tea house", "address_bar", 4)
    assert rows[4] == {"text": "tea apple", "type": "query", "found_in": "search_box",
                       "link": "https://www.google.com/search?q=tea+apple", "relevance": 600, "expansion": "alphabet",
                       "modifier": "a", "lookup_query": "tea a", "lookup_position": 1, "related_query": None, "entity": None}
    assert [row["modifier"] for row in rows[4:]] == list("abcdefghijklmnopqrstuvwxyz")
    assert not any("tea.com" in row["text"] for row in rows)                # the link is no keyword
    assert len({row["text"].casefold() for row in rows}) == len(rows)       # "Tea Near Me" is the seed's row again


def test_a_search_a_later_box_shows_is_the_boxs(monkeypatch):
    """The seed's address bar lists "tea vs coffee"; the box of "tea vs" shows it too, as an entity."""
    def suggestions(query, *args):
        if query == "tea vs":
            return [[["tea vs coffee", 46, [512], {"zh": "Tea vs. Coffee", "zi": "2019 film"}]], {}]
        return box("tea pot") if query == "tea" else box()

    def address_bar(query, *args):
        searches = ["tea vs coffee", "tea cosy"] if query == "tea" else []
        return ["", searches, [], [], {"google:suggesttype": ["QUERY"] * len(searches), "google:suggestrelevance": [700] * len(searches)}]

    monkeypatch.setattr(api, "fetch_suggestions", suggestions)
    monkeypatch.setattr(api, "fetch_address_bar", address_bar)
    rows = api._keywords_suggestions("tea", ["comparisons"], "web", "US", "en")[0]["suggestions"]
    assert [(row["text"], row["found_in"], row["lookup_query"]) for row in rows] == [
        ("tea pot", "search_box", "tea"), ("tea cosy", "address_bar", "tea"), ("tea vs coffee", "search_box", "tea vs")]
    assert rows[2]["type"] == "entity" and rows[2]["entity"]["title"] == "Tea vs. Coffee"


def test_keywords_default_expansion_and_questions(monkeypatch):
    asked = []
    monkeypatch.setattr(api, "fetch_suggestions", lambda q, *a: asked.append(q) or box(q + " x"))
    monkeypatch.setattr(api, "fetch_address_bar", lambda *a: None)
    monkeypatch.setattr(api, "cached_call", lambda namespace, data, fn, ttl: fn(**data))
    answer = api.keywords_suggestions(query="tea", expand=None, source="web", country="US", language="en")
    assert answer["expand"] == ["alphabet"] and answer["lookups_count"] == 27
    asked.clear()
    answer = api.keywords_suggestions(query="tea", expand=["questions", "comparisons"], source="web", country="US", language="en")
    assert "how tea" in asked and "tea vs" in asked and answer["lookups_count"] == 1 + 12 + 5
    assert answer["suggestions"][1]["expansion"] == "questions" and answer["suggestions"][1]["modifier"] == "what"


def test_keywords_of_a_seed_nobody_searches(monkeypatch):
    monkeypatch.setattr(api, "fetch_suggestions", lambda *a: data("web_no_result.txt"))
    monkeypatch.setattr(api, "fetch_address_bar", lambda *a: data("relevance_videos_empty.txt"))
    answer, is_whole = api._keywords_suggestions("xkqzjv wqpzx", ["numbers"], "web", "US", "en")
    assert answer["count"] == 0 and answer["suggestions"] == [] and answer["lookups_count"] == 11 and is_whole is True


def test_keywords_fail_when_a_lookup_fails(monkeypatch):
    def suggestions(query, *args):
        if query == "tea q":
            raise fetch.GoogleAutocompleteUpstreamError("HTTP 500")
        return box(query + " x")
    monkeypatch.setattr(api, "fetch_suggestions", suggestions)
    monkeypatch.setattr(api, "fetch_address_bar", lambda *a: None)
    with pytest.raises(fetch.GoogleAutocompleteUpstreamError):
        api._keywords_suggestions("tea", ["alphabet"], "web", "US", "en")


# ---- search/trending -----------------------------------------------------------------

def draws(monkeypatch, answers):
    asked = []

    def trending(country, language):
        asked.append((country, language))
        answer = answers[min(len(asked), len(answers)) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(api, "fetch_trending", trending)
    return asked


def test_trending_merges_draws_until_the_limit(monkeypatch):
    asked = draws(monkeypatch, [box("a", "b", "c"), box("b", "c", "d"), box("e", "A"), box("f")])
    answer = api._search_trending("US", None, 5)
    assert asked == [("US", "en-US")] * 3
    assert answer == {"country": "US", "language": "en-US", "count": 5, "suggestions": answer["suggestions"]}
    assert [row["text"] for row in answer["suggestions"]] == ["a", "b", "c", "d", "e"]
    assert all(list(row) == SHORT_ROW for row in answer["suggestions"])


def test_trending_one_draw_is_enough_for_ten(monkeypatch):
    asked = draws(monkeypatch, [data("trending_us.txt")])
    answer = api._search_trending("US", "en", 10)
    assert asked == [("US", "en")] and answer["count"] == 10 and answer["language"] == "en"
    assert answer["suggestions"][0]["text"] == "absolute batman animated series"


def test_trending_stops_at_the_calls_allowed(monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_AUTOCOMPLETE_TRENDING_MAX_CALLS", 4)
    asked = draws(monkeypatch, [box("a", "b"), box("a", "b")])
    answer = api._search_trending("US", "en", 50)
    assert len(asked) == 4 and answer["count"] == 2


def test_trending_pauses_between_draws(monkeypatch):
    pauses = []
    monkeypatch.setattr(api.time, "sleep", pauses.append)
    draws(monkeypatch, [box("a"), box("b"), box("c")])
    api._search_trending("US", "en", 3)
    assert pauses == [config.GOOGLE_AUTOCOMPLETE_TRENDING_CALL_GAP] * 2


def test_trending_rides_out_one_empty_draw(monkeypatch):
    asked = draws(monkeypatch, [box(), box("a", "b")])
    assert api._search_trending("US", "en", 2)["count"] == 2 and len(asked) == 2


def test_trending_falls_back_to_english_only_for_the_default_language(monkeypatch):
    asked = []

    def trending(country, language):
        asked.append(language)
        return box("joe ma") if language == "en" else box()
    monkeypatch.setattr(api, "fetch_trending", trending)
    answer = api._search_trending("HK", None, 1)
    assert asked == ["zh-HK", "zh-HK", "en"] and answer["language"] == "en" and answer["count"] == 1
    asked.clear()
    answer = api._search_trending("HK", "zh-HK", 1)
    assert asked == ["zh-HK", "zh-HK"] and answer == {"country": "HK", "language": "zh-HK", "count": 0, "suggestions": []}


def test_trending_keeps_what_it_has_when_a_later_draw_fails(monkeypatch):
    draws(monkeypatch, [box("a", "b"), fetch.GoogleAutocompleteBlocked("HTTP 429")])
    assert api._search_trending("US", "en", 20)["count"] == 2
    draws(monkeypatch, [fetch.GoogleAutocompleteBlocked("HTTP 429")])
    with pytest.raises(fetch.GoogleAutocompleteBlocked):
        api._search_trending("US", "en", 20)


# ---- search/related, places/suggestions ----------------------------------------------

def test_related(monkeypatch):
    monkeypatch.setattr(api, "fetch_related", lambda query, country, language: data("related_iphone_17.txt"))
    answer = api._search_related("iphone 17", "US", "en")
    assert {k: v for k, v in answer.items() if k != "suggestions"} == {
        "query": "iphone 17", "country": "US", "language": "en", "count": 10}
    assert all(list(row) == ["position"] + SHORT_ROW for row in answer["suggestions"])
    assert answer["suggestions"][1]["entity"]["knowledge_graph_id"] == "/g/11nhxfkh3m"


def test_places(monkeypatch):
    asked = []

    def places(query, country, language, latitude, longitude):
        asked.append((query, country, language, latitude, longitude))
        return data("places_pizza_nyc.txt")
    monkeypatch.setattr(api, "fetch_places", places)
    monkeypatch.setattr(api, "cached_call", lambda namespace, data, fn, ttl: fn(**data))
    answer = api.places_suggestions(query="pizza", country="US", language="en", location=(40.7128, -74.006))
    assert asked == [("pizza", "US", "en", 40.7128, -74.006)]
    assert answer["location"] == {"latitude": 40.7128, "longitude": -74.006} and answer["count"] == 5
    answer = api.places_suggestions(query="pizza", country="US", language="en", location=None)
    assert asked[-1] == ("pizza", "US", "en", None, None) and answer["location"] is None


def test_places_no_result(monkeypatch):
    monkeypatch.setattr(api, "fetch_places", lambda *a: data("places_no_result.txt"))
    assert api._places_suggestions("zxqvjkwpl qqq", "US", "en", None, None) == {
        "query": "zxqvjkwpl qqq", "location": None, "country": "US", "language": "en", "count": 0, "suggestions": []}
