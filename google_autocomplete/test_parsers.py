"""Offline tests for the Google autocomplete parsers, against the raw
answers in fixtures/ (captured 2026-11-27).

    python -m pytest google_autocomplete/test_parsers.py -q
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from google_autocomplete import parsers, refs  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")

SUGGESTION_KEYS = ["position", "text", "type", "link", "text_parts", "relevance", "related_query", "subtypes", "entity"]
ENTITY_KEYS = ["title", "subtitle", "link", "image", "images", "channel_id", "knowledge_graph_id", "feature_id", "place_id"]
PLACE_KEYS = ["position", "type", "name", "address", "text", "link", "latitude", "longitude", "country_code",
              "category", "image", "place_id", "feature_id", "knowledge_graph_id"]


def raw(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as f:
        return f.read()


def texts(parsed):
    return [row["text"] for row in parsed["suggestions"]]


def no_markup(value):
    """No tag, entity or data: URI is left anywhere in a parsed answer."""
    dumped = json.dumps(value, ensure_ascii=False)
    return "<b>" not in dumped and "</" not in dumped and "&amp;" not in dumped and "data:image" not in dumped


# ---- unwrap --------------------------------------------------------------------------

def test_unwrap_reads_the_guard_the_callback_and_plain_json():
    assert parsers.unwrap(")]}'\n[[], {}]") == [[], {}]
    assert parsers.unwrap('window.google.ac.h(["q",[],{"k":1}])') == ["q", [], {"k": 1}]
    assert parsers.unwrap('{"l": ["a"]}') == {"l": ["a"]}
    assert parsers.unwrap([["x"]]) == [["x"]]


@pytest.mark.parametrize("body", ["", "<!DOCTYPE html><title>Sorry</title>", ")]}'\n<html>", "window.google.ac.h(not json)"])
def test_unwrap_refuses_what_is_not_an_answer(body):
    with pytest.raises(parsers.NotSuggestions):
        parsers.unwrap(body)


def test_the_400_page_is_not_an_answer():
    with pytest.raises(parsers.NotSuggestions):
        parsers.parse_suggestions(raw("query_too_long_400.html"))


# ---- the search boxes ----------------------------------------------------------------

@pytest.mark.parametrize("name, source, count", [
    ("web_coffee.txt", "web", 10),
    ("web_how_to_ai_prompt.txt", "web", 10),
    ("web_why_coffee_place_entities.txt", "web", 10),
    ("web_coffee_cursor_start.txt", "web", 10),
    ("web_coffee_ai_prompt_flag_86.txt", "web", 10),
    ("web_jobs_local_rows.txt", "web", 8),
    ("images_coffee.txt", "images", 10),
    ("news_coffee_corrected.txt", "news", 10),
    ("videos_coffee_mak.txt", "videos", 10),
    ("shopping_coffee_mak.txt", "shopping", 10),
    ("youtube_coffee.js", "youtube", 14),
])
def test_every_box_parses_into_the_same_row(name, source, count):
    parsed = parsers.parse_suggestions(raw(name), source)
    rows = parsed["suggestions"]
    assert len(rows) == count
    assert [row["position"] for row in rows] == list(range(1, count + 1))
    for row in rows:
        assert list(row) == SUGGESTION_KEYS
        assert row["text"] and row["type"] in ("query", "entity", "ai_prompt")
        assert row["link"].startswith(refs.SOURCES[source]["results"].split("{q}")[0])
        assert all(isinstance(s, int) for s in row["subtypes"])
        assert row["relevance"] is None
        if row["entity"] is not None:
            assert list(row["entity"]) == ENTITY_KEYS
    assert no_markup(parsed)


def test_web_coffee():
    parsed = parsers.parse_suggestions(raw("web_coffee.txt"))
    assert parsed["corrected_query"] is None
    assert texts(parsed)[:4] == ["coffee near me", "coffee shops near me", "coffee", "coffee table"]
    first = parsed["suggestions"][0]
    assert first == {
        "position": 1, "text": "coffee near me", "type": "query",
        "link": "https://www.google.com/search?q=coffee+near+me",
        "text_parts": [{"text": "coffee", "is_completion": False}, {"text": " near me", "is_completion": True}],
        "relevance": None, "related_query": None, "subtypes": [512, 433], "entity": None,
    }
    entity_row = parsed["suggestions"][2]
    assert entity_row["type"] == "entity" and entity_row["text_parts"] is None
    assert entity_row["entity"] == {
        "title": "Coffee", "subtitle": "Beverage", "link": None,
        "image": "https://encrypted-tbn0.gstatic.com/images?q=tbn:ANd9GcTKC_I8QIjb7SQ5-mGEidfsLHwy8hnAiZ3wFDmdZTOCJ85mtKisBCvJLRI&s=10",
        "images": [], "channel_id": None, "knowledge_graph_id": "/m/02vqfm", "feature_id": None, "place_id": None,
    }
    bean = parsed["suggestions"][6]["entity"]
    assert bean["title"] == "The Coffee Bean & Tea Leaf"        # &amp; in the raw answer
    assert bean["subtitle"] is None                             # "" in the raw answer


def test_an_ai_prompt_row_names_the_search_it_was_made_from():
    parsed = parsers.parse_suggestions(raw("web_how_to_ai_prompt.txt"))
    prompts = [row for row in parsed["suggestions"] if row["type"] == "ai_prompt"]
    assert len(prompts) == 1
    assert prompts[0]["text"] == "Walk me through cooking a turkey in the oven and tracking doneness"
    assert prompts[0]["related_query"] == "how to cook a turkey in the oven"
    assert prompts[0]["entity"] is None
    film = next(row for row in parsed["suggestions"] if row["type"] == "entity")
    assert film["entity"]["title"] == "How to Lose a Guy in 10 Days" and film["entity"]["subtitle"] == "2003 film"
    assert all(row["related_query"] is None for row in parsed["suggestions"] if row["type"] != "ai_prompt")


def test_an_ai_prompt_is_known_by_its_subtype_whichever_flag_it_carries():
    name = "web_coffee_ai_prompt_flag_86.txt"
    row = next(r for r in parsers.unwrap(raw(name))[0] if "Recommend" in r[0])
    assert row[3]["zf"] == 86 and parsers.AI_PROMPT_SUBTYPE in row[2]
    prompts = [r for r in parsers.parse_suggestions(raw(name))["suggestions"] if r["type"] == "ai_prompt"]
    assert [p["text"] for p in prompts] == ["Recommend coffee table styles, shapes, and materials based on living room layout"]
    assert prompts[0]["related_query"] == "coffee table"
    for extra in ({"zf": 112}, {"zf": 86}, {}):
        assert parsers.parse_row(["<b>Compare</b> crms", 0, [512, 882], extra])["type"] == "ai_prompt"
    assert parsers.parse_row(["compare crms", 0, [512, 433], {}])["type"] == "query"


def test_the_rows_made_from_our_own_address_are_left_out():
    """gl=de asked from a US server: Google puts "jobs texas" and "jobs california" first."""
    name = "web_jobs_local_rows.txt"
    sent = [r[0] for r in parsers.unwrap(raw(name))[0]]
    assert sent[:2] == ["jobs<b> texas</b>", "jobs<b> california</b>"] and len(sent) == 10
    rows = parsers.parse_suggestions(raw(name))["suggestions"]
    assert [row["position"] for row in rows] == list(range(1, 9))
    assert rows[0]["text"] == "jobs"
    assert not any(parsers.LOCAL_SUBTYPE in row["subtypes"] for row in rows)
    assert not any("texas" in row["text"] or "california" in row["text"] for row in rows)


def test_a_place_entity_carries_its_maps_ids():
    parsed = parsers.parse_suggestions(raw("web_why_coffee_place_entities.txt"))
    place = next(row["entity"] for row in parsed["suggestions"] if row["text"] == "why coffee bar and kitchen")
    assert place["subtitle"] == "Restaurant · Wilmington, NC"
    assert place["knowledge_graph_id"] == "/g/11x8hyvxgn"
    assert place["feature_id"] == "0x89a9f5d6f0073947:0x6c885b11f6d97509"
    assert place["place_id"] == "ChIJRzkH8Nb1qYkRCXXZ9hFbiGw"
    assert place["link"] == ("https://www.google.com/maps/search/?api=1&query=Why+Coffee%3F+Bar+and+Kitchen"
                             "&query_place_id=ChIJRzkH8Nb1qYkRCXXZ9hFbiGw")
    assert place["channel_id"] is None
    prompt = next(row for row in parsed["suggestions"] if row["type"] == "ai_prompt")
    assert prompt["text_parts"] == [
        {"text": "Explain ", "is_completion": True}, {"text": "why coffee", "is_completion": False},
        {"text": " is bad for you and who should avoid it", "is_completion": True}]


def test_the_ids_are_left_out_when_the_switch_is_off():
    parsed = parsers.parse_suggestions(raw("web_why_coffee_place_entities.txt"), with_ids=False)
    for row in parsed["suggestions"]:
        if row["entity"]:
            assert list(row["entity"]) == ["title", "subtitle", "link", "image", "images", "channel_id"]
            assert row["entity"]["link"] is None        # a place's page needs its place id
    places = parsers.parse_places(raw("places_pizza_nyc.txt"), with_ids=False)
    for row in places["suggestions"]:
        assert "place_id" not in row and "feature_id" not in row and "knowledge_graph_id" not in row
        assert "query_place_id" not in row["link"]


def test_the_cursor_at_the_start_puts_words_in_front():
    assert texts(parsers.parse_suggestions(raw("web_coffee_cursor_start.txt")))[1:4] == [
        "ryze mushroom coffee", "ninja coffee machine", "davidoff coffee"]


def test_a_text_nobody_types_answers_no_rows():
    assert parsers.parse_suggestions(raw("web_no_result.txt")) == {"corrected_query": None, "suggestions": []}
    assert parsers.parse_suggestions(raw("youtube_no_result.js"), "youtube") == {
        "corrected_query": "xkqzjv wqpzx vvkqj xqw", "suggestions": []}


def test_the_news_box_corrects_the_query():
    parsed = parsers.parse_suggestions(raw("news_coffee_corrected.txt"), "news")
    assert parsed["corrected_query"] == "koffee"
    assert texts(parsed)[0] == "koffee with karan"
    assert parsed["suggestions"][0]["text_parts"] == [{"text": "koffee with karan", "is_completion": True}]
    assert parsed["suggestions"][0]["link"] == "https://www.google.com/search?q=koffee+with+karan&tbm=nws"


def test_youtube():
    parsed = parsers.parse_suggestions(raw("youtube_coffee.js"), "youtube")
    assert texts(parsed)[:3] == ["coffeezilla", "coffee", "coffee shop"]
    first = parsed["suggestions"][0]
    assert first["link"] == "https://www.youtube.com/results?search_query=coffeezilla"
    assert first["text_parts"] is None              # the YouTube box marks nothing
    assert first["type"] == "entity" and first["entity"] == {
        "title": "Coffeezilla", "subtitle": "@Coffeezilla",
        "link": "https://www.youtube.com/channel/UCFQMnBA3CS502aghlcr0_aw",
        "image": "https://yt3.googleusercontent.com/ytc/AIdro_mVUvcD5lwHuz4aiZwH7UCnibCj1u5hquxT8rff1zTGZ6w=s88-c-k-c0x00ffffff-no-rj",
        "images": [], "channel_id": "UCFQMnBA3CS502aghlcr0_aw", "knowledge_graph_id": "/g/11tg5y6x6y",
        "feature_id": None, "place_id": None,
    }
    assert [row["type"] for row in parsed["suggestions"][1:]] == ["query"] * 13


def test_a_youtube_entity_that_is_not_a_channel():
    row = ["crime patrol", 0, [512, 433, 131, 47], {
        "zae": "/m/0bbz9y7", "zaf": "Indian television series", "zai": "https://encrypted-tbn2.gstatic.com/images?q=tbn:x",
        "zao": "Crime Patrol", "zaq": "http://google.com/search?tbm=isch&q=Crime+Patrol"}]
    parsed = parsers.parse_row(row, "youtube")
    assert parsed["type"] == "entity"
    assert parsed["entity"]["title"] == "Crime Patrol" and parsed["entity"]["subtitle"] == "Indian television series"
    assert parsed["entity"]["channel_id"] is None and parsed["entity"]["link"] is None
    assert parsed["entity"]["knowledge_graph_id"] == "/m/0bbz9y7"
    assert "knowledge_graph_id" not in parsers.parse_row(row, "youtube", with_ids=False)["entity"]


@pytest.mark.parametrize("marked, expected", [
    ("coffee<b> near me</b>", [("coffee", False), (" near me", True)]),
    ("<b>nescafe </b>coffee", [("nescafe ", True), ("coffee", False)]),
    ("<b>koffee</b><b> with karan</b>", [("koffee with karan", True)]),
    ("best<b> creamer </b>for coffee", [("best", False), (" creamer ", True), ("for coffee", False)]),
    ("café<b> l&#39;air</b>", [("café", False), (" l'air", True)]),
    ("coffee", None), ("", None), (None, None), (5, None),
])
def test_text_parts(marked, expected):
    parts = parsers.text_parts(marked)
    assert (parts and [(p["text"], p["is_completion"]) for p in parts]) == expected


def test_a_row_without_text_or_shape_is_skipped():
    assert parsers.parse_row([]) is None
    assert parsers.parse_row(["", 0, []]) is None
    assert parsers.parse_row(None) is None
    assert parsers.parse_row(["tea"])["subtypes"] == []
    assert parsers.parse_suggestions([[["tea", 0, [512]], [], None, ["<b></b>"]], {}])["suggestions"][0]["text"] == "tea"
    with pytest.raises(parsers.NotSuggestions):
        parsers.parse_suggestions({"error": 1})


# ---- the entity token ----------------------------------------------------------------

@pytest.mark.parametrize("token, expected", [
    ("eJzj4tTP1TcwKitMyzVgdGDwYkvOT0tLTQUAQSgGJA", ("/m/02vqfm", None)),
    ("eJzj4tVP1zc0zDFKjjfJNjM1YHRg8OLMLMjIz0tVMDQFAGu4B3Y", ("/g/11l2c_4k65", None)),
    ("eJzj4tZP1zcsySi0ME82N2C0UjGoMLY0SE5LMbFMtDA3Mkk1SrEyqDAzNzcwNEoyTkxNtEhMNvLiS85PS0tNVcjIz01VSC4AAHbfE38",
     ("/g/1thq87c7", "0x390cfd49a8724e2d:0x677012b3aea8ac2")),
    ("", (None, None)), (None, (None, None)), ("not a token", (None, None)), ("eJwDAAAAAAE", (None, None)),
])
def test_decode_entity_token(token, expected):
    ids = parsers.decode_entity_token(token)
    assert (ids["knowledge_graph_id"], ids["feature_id"]) == expected


# ---- the address bar -----------------------------------------------------------------

LOOKUP_KEYS = ["position", "text", "type", "found_in", "link", "text_parts", "relevance", "related_query", "subtypes", "entity"]


def test_the_address_bar():
    bar = parsers.parse_address_bar(raw("relevance_coffee.txt"))
    assert bar["verbatim_relevance"] == 1300
    assert len(bar["by_text"]) == len(bar["searches"]) == 15
    assert bar["by_text"]["coffee near me"] == 1250 and bar["by_text"]["coffee cake"] == 550
    assert bar["searches"][0] == {"text": "coffee near me", "relevance": 1250, "subtypes": [512, 433]}
    assert [search["relevance"] for search in bar["searches"]] == sorted((search["relevance"] for search in bar["searches"]), reverse=True)


def test_a_link_is_no_keyword():
    name = "address_bar_facebook_link.txt"
    assert parsers.unwrap(raw(name))[1][1] == "https://www.facebook.com/"
    bar = parsers.parse_address_bar(raw(name))
    texts_ = [search["text"] for search in bar["searches"]]
    assert texts_[:3] == ["facebook marketplace", "facebook login", "facebook app"]
    assert not any("http" in text for text in texts_) and not any("http" in text for text in bar["by_text"])


def test_a_calculation_is_no_keyword():
    bar = parsers.parse_address_bar(raw("address_bar_calculator.txt"))
    assert parsers.unwrap(raw("address_bar_calculator.txt"))[1][0] == "= 4"
    assert [search["text"] for search in bar["searches"]][:2] == ["2+2=5", "2+2/2"] and len(bar["searches"]) == 15
    only = parsers.parse_address_bar(raw("address_bar_calculator_only.txt"))        # it has no list of subtypes at all
    assert only == {"verbatim_relevance": 1300, "by_text": {}, "searches": []}


def test_the_address_bar_leaves_the_rows_made_from_our_own_address_out():
    name = "address_bar_jobs_local_rows.txt"
    assert parsers.unwrap(raw(name))[1][:2] == ["jobs texas", "jobs california"]
    searches = parsers.parse_address_bar(raw(name))["searches"]
    assert len(searches) == 13 and searches[0]["text"] == "jobsuche"
    assert not any(parsers.LOCAL_SUBTYPE in search["subtypes"] for search in searches)


def test_a_kind_of_row_nobody_has_seen_yet_is_no_search():
    data = ["tea", ["tea pot", "tea time", "a thing"], [], [], {"google:suggesttype": ["QUERY", None, "SOMETHING_NEW"],
                                                              "google:suggestrelevance": [600, 599, 598]}]
    assert [search["text"] for search in parsers.parse_address_bar(data)["searches"]] == ["tea pot"]
    assert parsers.parse_address_bar(["tea", ["tea pot"], [], [], {}])["searches"] == []      # no kinds named: none taken


def test_an_address_bar_answer_without_rows():
    empty = {"verbatim_relevance": 1300, "by_text": {}, "searches": []}
    assert parsers.parse_address_bar(raw("relevance_videos_empty.txt")) == empty
    with pytest.raises(parsers.NotSuggestions):
        parsers.parse_address_bar("<html>")


def test_a_lookup_lists_the_box_first_then_what_only_the_address_bar_has():
    box = parsers.parse_suggestions(raw("web_coffee.txt"))["suggestions"]
    rows = parsers.lookup_rows(box, parsers.parse_address_bar(raw("relevance_coffee.txt")), "web")
    assert all(list(row) == LOOKUP_KEYS for row in rows)
    assert [row["position"] for row in rows] == list(range(1, 18))
    assert [row["found_in"] for row in rows] == ["search_box"] * 10 + ["address_bar"] * 7
    assert [row["text"] for row in rows[:10]] == [row["text"] for row in box]
    assert [row["text"] for row in rows[10:]] == ["coffee open on thanksgiving", "coffee grinder", "coffee cake recipe", "coffee creamer",
                                                 "coffee open near me", "coffee near me open now", "coffee cake"]
    assert [row["relevance"] for row in rows[:4]] == [1250, 1000, None, 601]      # "coffee" itself is not in the address bar's list
    assert rows[11] == {"position": 12, "text": "coffee grinder", "type": "query", "found_in": "address_bar",
                        "link": "https://www.google.com/search?q=coffee+grinder", "text_parts": None, "relevance": 555,
                        "related_query": None, "subtypes": [512, 433, 131], "entity": None}
    assert len({row["text"].casefold() for row in rows}) == 17


@pytest.mark.parametrize("one, other, same", [
    ("taylor swift you\u2019re on your own kid", "Taylor Swift you're on your own kid", True),
    ("coffee  shop", "coffee shop", True), ("\u201cbest\u201d coffee", '"best" coffee', True), ("\uff43offee", "coffee", True),
    ("c++", "c", False), ("c#", "c++", False), ("shoes under $50", "shoes under 50", False), ("coffee shops", "coffee shop", False),
    ("shoes men adidas", "shoes adidas men", False), ("at&t", "att", False), ("caf\u00e9", "cafe", False),
    ("\u0915\u0949\u092b\u0940", "\u0915\u0949\u092b\u093c\u0940", False),
])
def test_what_makes_two_suggestions_the_same_search(one, other, same):
    assert (parsers.search_key(one) == parsers.search_key(other)) is same


def test_a_lookup_without_the_address_bar_is_the_box_alone():
    box = parsers.parse_suggestions(raw("web_coffee.txt"))["suggestions"]
    for address_bar in (None, {}, parsers.parse_address_bar(raw("relevance_videos_empty.txt"))):
        rows = parsers.lookup_rows(box, address_bar, "web")
        assert len(rows) == 10 and {row["found_in"] for row in rows} == {"search_box"}
        assert all(row["relevance"] is None for row in rows) and rows[2]["entity"]["title"] == "Coffee"
    assert parsers.lookup_rows([], None, "web") == []


def test_a_search_both_lists_have_is_listed_once():
    bar = {"by_text": {"tea pot": 600}, "searches": [{"text": "Tea Pot", "relevance": 600, "subtypes": []},
                                                     {"text": "tea time", "relevance": 599, "subtypes": [512]}]}
    box = parsers.parse_suggestions([[["tea pot", 0, [512]]], {}])["suggestions"]
    rows = parsers.lookup_rows(box, bar, "youtube")
    assert [(row["text"], row["found_in"], row["relevance"]) for row in rows] == [("tea pot", "search_box", 600), ("tea time", "address_bar", 599)]
    assert rows[1]["link"] == "https://www.youtube.com/results?search_query=tea+time"


# ---- trending ------------------------------------------------------------------------

def test_trending():
    rows = parsers.parse_trending_rows(raw("trending_us.txt"))
    assert len(rows) == 10
    assert rows[0]["text"] == "absolute batman animated series"
    assert all("position" not in row and row["type"] == "query" for row in rows)
    assert all(not any(key.startswith("_") for key in row) for row in rows)


def test_a_trending_entity_keeps_its_ids_and_drops_the_inline_picture():
    rows = parsers.parse_trending_rows(raw("trending_gb_entity.txt"))
    entity = next(row["entity"] for row in rows if row["entity"])
    assert entity["title"] == "Wales national rugby union team"
    assert entity["knowledge_graph_id"] == "/m/03b3v4"
    assert entity["image"] is None                  # sent as a data: URI, which is not a link
    assert no_markup(rows)


def test_a_country_asked_in_another_language_has_no_trending_list():
    assert parsers.parse_trending_rows(raw("trending_empty.txt")) == []


# ---- related -------------------------------------------------------------------------

def test_related_leaves_the_trending_filler_out():
    parsed = parsers.parse_related(raw("related_coffee.txt"))
    assert texts(parsed) == ["coffee near me", "coffee shops near me", "coffee shop", "coffee nearby", "coffee open now",
                             "coffee beans", "coffee types", "coffee brands", "coffee nescafe", "cafe"]
    assert [row["position"] for row in parsed["suggestions"]] == list(range(1, 11))
    assert len(parsers.unwrap(raw("related_coffee.txt"))[0]) == 20      # the other ten are trending searches
    beans = parsed["suggestions"][5]["entity"]
    assert beans["title"] == "Coffee bean" and len(beans["images"]) == 3
    assert beans["image"] == beans["images"][0]                         # the picture itself came as a data: URI
    assert no_markup(parsed)


def test_related_entities():
    parsed = parsers.parse_related(raw("related_iphone_17.txt"))
    assert texts(parsed)[:3] == ["iphone 18", "iphone 17 pro max", "iphone 17 pro"]
    pro_max = parsed["suggestions"][1]
    assert pro_max["type"] == "entity"
    assert pro_max["entity"]["title"] == "Apple iPhone 17 Pro Max" and pro_max["entity"]["subtitle"] == "Mobile phone"
    assert pro_max["entity"]["knowledge_graph_id"] == "/g/11nhxfkh3m" and pro_max["entity"]["image"] is None


def test_related_without_groups_keeps_what_is_not_trending():
    data = [[["tea near me", 0, [512]], ["a trend", 0, [3, 143], {"zf": 33}]], {}]
    assert texts(parsers.parse_related(data)) == ["tea near me"]


# ---- places --------------------------------------------------------------------------

@pytest.mark.parametrize("name, kinds", [
    ("places_pizza_nyc.txt", ["query", "chain", "chain", "place", "chain"]),
    ("places_coffee_nyc.txt", ["query", "query", "query", "place", "chain"]),
    ("places_address_nyc.txt", ["place"] * 5),
    ("places_central_park_ja.txt", ["place"] * 5),
    ("places_grand_central_station.txt", ["place", "station", "station", "place", "place"]),
    ("places_no_result.txt", []),
])
def test_places_rows(name, kinds):
    parsed = parsers.parse_places(raw(name))
    assert [row["type"] for row in parsed["suggestions"]] == kinds
    for row in parsed["suggestions"]:
        assert list(row) == PLACE_KEYS
        assert row["name"] and row["text"] and row["link"].startswith("https://www.google.com/maps/search/?api=1&query=")
        if row["type"] in ("query", "chain"):
            assert row["address"] is None and row["latitude"] is None and row["place_id"] is None
        if row["feature_id"]:
            assert row["place_id"] == refs.place_id_of(row["feature_id"])      # the site's own id = the packed feature id
    assert no_markup(parsed)


def test_a_place():
    place = parsers.parse_places(raw("places_pizza_nyc.txt"))["suggestions"][3]
    assert place == {
        "position": 4, "type": "place", "name": "Pizza Studio Tamaki", "address": "Saint Marks Place, New York, NY",
        "text": "Pizza Studio Tamaki, Saint Marks Place, New York, NY",
        "link": ("https://www.google.com/maps/search/?api=1&query=Pizza+Studio+Tamaki%2C+Saint+Marks+Place%2C+New+York%2C+NY"
                 "&query_place_id=ChIJ6wRqGwBZwokRvMOkIKk6DIc"),
        "latitude": 40.7269085, "longitude": -73.98334729999999, "country_code": "US", "category": None, "image": None,
        "place_id": "ChIJ6wRqGwBZwokRvMOkIKk6DIc", "feature_id": "0x89c259001b6a04eb:0x870c3aa920a4c3bc",
        "knowledge_graph_id": "/g/11z3cxy1j4",
    }


def test_a_station_is_a_place_of_its_own_kind():
    station = parsers.parse_places(raw("places_grand_central_station.txt"))["suggestions"][1]
    assert station == {
        "position": 2, "type": "station", "name": "Grand Central Station", "address": "East 42nd Street, New York, NY",
        "text": "Grand Central Station, East 42nd Street, New York, NY",
        "link": ("https://www.google.com/maps/search/?api=1&query=Grand+Central+Station%2C+East+42nd+Street%2C+New+York%2C+NY"
                 "&query_place_id=ChIJ_4EAi-pZwokRWe5T1JmmWmc"),
        "latitude": 40.7527986, "longitude": -73.9786961, "country_code": "US", "category": None, "image": None,
        "place_id": "ChIJ_4EAi-pZwokRWe5T1JmmWmc", "feature_id": "0x89c259ea8b0081ff:0x675aa699d453ee59",
        "knowledge_graph_id": "/m/05c3qzw",
    }


def test_a_kind_nobody_has_seen_yet_is_not_lost():
    def row(kind, latitude=None):
        slot = [None] * 35
        slot[0], slot[1], slot[2], slot[3] = ["A name, A street"], ["A name"], ["A street"], kind
        slot[11] = [None, None, latitude, 2.0] if latitude is not None else None
        return [None] * 22 + [slot]
    located = parsers.parse_place_row(row(9, 1.0))
    assert located["type"] == "place" and located["address"] == "A street" and located["latitude"] == 1.0
    assert parsers.parse_place_row(row(9))["type"] == "query"
    assert parsers.parse_place_row(row(None))["type"] == "query"
    assert parsers.parse_place_row(row(parsers.NO_RESULT_KIND)) is None


def test_a_chain_and_a_category_search():
    pizza = parsers.parse_places(raw("places_pizza_nyc.txt"))["suggestions"]
    assert pizza[1]["name"] == "Pizza Hut" and pizza[1]["image"].startswith("https://encrypted-tbn2.gstatic.com/")
    assert pizza[1]["address"] is None              # the site prints "See locations" there
    coffee = parsers.parse_places(raw("places_coffee_nyc.txt"))["suggestions"]
    assert [row["category"] for row in coffee] == [None, "coffee_shop", "cafe", None, None]


def test_a_street_has_a_position_and_no_ids():
    street = parsers.parse_places(raw("places_address_nyc.txt"))["suggestions"][3]
    assert street["name"] == "350 Fifth Avenue" and street["address"] == "New York, NY"
    assert (street["latitude"], street["longitude"]) == (40.7745062, -73.9655418)
    assert street["place_id"] is None and street["feature_id"] is None and street["knowledge_graph_id"] is None
    assert "query_place_id" not in street["link"]


def test_places_in_another_language():
    park = parsers.parse_places(raw("places_central_park_ja.txt"))["suggestions"][0]
    assert park["name"] == "Central Park" and park["address"] == "ニューヨーク ニューヨーク州"
    assert park["knowledge_graph_id"] == "/m/09c7v"


def test_places_refuses_what_is_not_an_answer():
    with pytest.raises(parsers.NotSuggestions):
        parsers.parse_places("<html>")
    with pytest.raises(parsers.NotSuggestions):
        parsers.parse_places({"x": 1})
    assert parsers.parse_places([["q", None]]) == {"suggestions": []}
    assert parsers.parse_place_row([None] * 30) is None
