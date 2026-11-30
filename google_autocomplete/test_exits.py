"""Offline tests for the exits of the Google autocomplete calls: what moves a
call to the exit behind the configured one, how long the calls stay there, how
they come back, and that an answer made of many calls neither loses nor repeats
a row on the way. No network: the sessions are fakes, one per exit.

    python -m pytest google_autocomplete/test_exits.py -q
"""
import collections
import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlsplit

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import egress  # noqa: E402
from google_autocomplete import api, fetch  # noqa: E402
from google_autocomplete import cache_config as ttl  # noqa: E402
from scraper_utils import retry  # noqa: E402
from scraper_utils.testing import hosted_only  # noqa: E402

REST = 300


class Response:
    def __init__(self, status_code=200, text=None):
        self.status_code, self.text, self.headers = status_code, text, {}


CAPTCHA_PAGE = "<!DOCTYPE html PUBLIC '-//W3C//DTD HTML 4.01 Transitional//EN'><html><head><title>Sorry</title></head></html>"
REFUSALS = [Response(429, "rate"), Response(403, "no"), Response(302, ""), Response(200, CAPTCHA_PAGE)]


def answer_to(url):
    """What Google answers: two searches per text, in the box's form or in the address bar's."""
    query = {name: values[0] for name, values in parse_qs(urlsplit(url).query, keep_blank_values=True).items()}
    text = query.get("q") or query.get("pq") or "trending"
    if query.get("client") == "chrome":
        data = [text, [f"{text} one", f"{text} bar"], [], [],
                {"google:suggesttype": ["QUERY", "QUERY"], "google:suggestrelevance": [700, 600],
                 "google:suggestsubtypes": [[512], [512]], "google:verbatimrelevance": 1300}]
    else:
        data = [[[f"{text} one", 0, [512]], [f"{text} two", 0, [512]]], {}]
    return Response(text=")]}'\n" + json.dumps(data))


class Exit:
    """What stands behind one exit: every thread's session of it is this one object."""

    def __init__(self, name):
        self.name, self.lock = name, threading.Lock()
        self.calls, self.answered, self.refuses = [], [], lambda url, number: None
        self.cookies, self.closed = {}, 0

    def get(self, url, **kwargs):
        with self.lock:
            self.calls.append(url)
            number = len(self.calls)
        refusal = self.refuses(url, number)         # outside the lock: it may make calls of its own
        if isinstance(refusal, Exception):
            raise refusal
        if refusal is not None:
            return refusal
        with self.lock:
            self.answered.append(url)
        return answer_to(url)

    def close(self):
        self.closed += 1


@pytest.fixture
def exits(monkeypatch):
    """The own address with the gateway behind it, a clock the test moves, and the pauses that were made."""
    kept = {name: Exit(name) for name in ("direct", "gateway", "datacenter:isp")}
    clock = [1000.0]
    pauses = []
    monkeypatch.setattr(config, "GOOGLE_AUTOCOMPLETE_EXIT", "direct")
    monkeypatch.setattr(config, "GOOGLE_AUTOCOMPLETE_FALLBACK_EXITS", (("gateway", REST),))
    monkeypatch.setattr(config, "GOOGLE_AUTOCOMPLETE_RELEVANCE", True)
    monkeypatch.setattr(config, "GOOGLE_AUTOCOMPLETE_ENTITY_IDS", True)
    monkeypatch.setattr(egress, "exit_session", lambda exit, impersonate: kept[exit])
    monkeypatch.setattr(fetch, "_local", threading.local())
    monkeypatch.setattr(fetch, "_held_step", 0)
    monkeypatch.setattr(fetch, "_held_until", 0.0)
    monkeypatch.setattr(fetch, "_now", lambda: clock[0])
    monkeypatch.setattr(retry.time, "sleep", pauses.append)
    kept["clock"], kept["pauses"] = clock, pauses
    # A pool of its own that ends with the test: a call left behind would run on with the patches gone.
    with ThreadPoolExecutor(max_workers=8) as pool:
        monkeypatch.setattr(api, "_pool", pool)
        yield kept


def ask(text="coffee"):
    return fetch.fetch_suggestions(text, "web", "US", "en", len(text))


def made(exits):
    """How many calls went to each exit so far: (the own address, the gateway)."""
    return len(exits["direct"].calls), len(exits["gateway"].calls)


# ---- the switch ----------------------------------------------------------------------

@pytest.mark.parametrize("refusal", REFUSALS, ids=["429", "403", "redirect", "page"])
def test_a_refused_call_goes_out_through_the_gateway_at_once(exits, refusal):
    exits["direct"].refuses = lambda url, number: refusal
    assert ask()[0][0][0] == "coffee one"
    assert made(exits) == (1, 1) and not any(exits["pauses"])
    assert exits["direct"].calls == exits["gateway"].calls              # the same call, word for word
    assert exits["direct"].closed == 1 and exits["gateway"].closed == 0


@pytest.mark.parametrize("failure", [Response(500, "oops"), Response(503, "busy"), TimeoutError("slow"), ConnectionError("reset")],
                         ids=["500", "503", "timeout", "reset"])
def test_a_failure_that_is_no_refusal_stays_on_its_exit(exits, failure):
    exits["direct"].refuses = lambda url, number: failure
    with pytest.raises(fetch.GoogleAutocompleteUpstreamError) as e:
        ask()
    assert not isinstance(e.value, fetch.GoogleAutocompleteBlocked)
    assert made(exits) == (config.MAX_RETRIES, 0)
    assert exits["pauses"] == [config.RETRY_BACKOFF * n for n in range(1, config.MAX_RETRIES)]


def test_a_rejected_text_is_an_answer(exits):
    exits["direct"].refuses = lambda url, number: Response(400, "<html>")
    with pytest.raises(fetch.GoogleAutocompleteBadRequest):
        ask()
    assert made(exits) == (1, 0)


def test_a_refusal_after_another_failure_moves_too(exits):
    exits["direct"].refuses = lambda url, number: TimeoutError("slow") if number == 1 else Response(429, "")
    ask()
    assert made(exits) == (2, 1) and exits["pauses"][0] == config.RETRY_BACKOFF and not exits["pauses"][1]


def test_a_failure_of_the_gateway_is_tried_again_there(exits):
    exits["direct"].refuses = lambda url, number: Response(429, "")
    exits["gateway"].refuses = lambda url, number: TimeoutError("slow") if number == 1 else None
    ask()
    assert made(exits) == (1, 2)
    ask()
    assert made(exits) == (1, 3)                    # it answered in the end: the calls stay on it


def test_the_switch_is_for_every_thread(exits):
    exits["direct"].refuses = lambda url, number: Response(429, "")
    ask()
    other = threading.Thread(target=ask)
    other.start()
    other.join()
    assert made(exits) == (1, 2)


def test_the_order_of_the_exits(exits, monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_AUTOCOMPLETE_FALLBACK_EXITS", (("gateway", REST), ("datacenter:isp", 60)))
    exits["direct"].refuses = exits["gateway"].refuses = lambda url, number: Response(429, "")
    ask()
    assert made(exits) == (1, 1) and len(exits["datacenter:isp"].calls) == 1
    ask()
    assert made(exits) == (1, 1) and len(exits["datacenter:isp"].calls) == 2          # straight to the one that answered
    exits["clock"][0] += 61                                                           # for its own seconds, not the gateway's
    exits["direct"].refuses = lambda url, number: None
    ask()
    assert made(exits) == (2, 1)


# ---- the cap -------------------------------------------------------------------------

def test_a_call_every_exit_refuses_is_tried_as_often_as_before_and_moves_nothing(exits):
    exits["direct"].refuses = exits["gateway"].refuses = lambda url, number: Response(429, "")
    with pytest.raises(fetch.GoogleAutocompleteBlocked):
        ask()
    assert made(exits) == (1, config.MAX_RETRIES - 1)
    exits["direct"].refuses = lambda url, number: None
    ask("tea")
    assert exits["direct"].calls[-1].startswith("https://www.google.com/complete/s?q=tea")        # the own address was not left
    assert made(exits) == (2, config.MAX_RETRIES - 1)


def test_the_knob_off_is_the_one_exit_as_before(exits, monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_AUTOCOMPLETE_FALLBACK_EXITS", ())
    exits["direct"].refuses = lambda url, number: Response(429, "")
    with pytest.raises(fetch.GoogleAutocompleteBlocked):
        ask()
    assert made(exits) == (config.MAX_RETRIES, 0)
    assert exits["pauses"] == [config.RETRY_BACKOFF * n for n in range(1, config.MAX_RETRIES)]


def test_the_knob_turned_off_during_a_hold_brings_the_calls_back(exits, monkeypatch):
    exits["direct"].refuses = lambda url, number: Response(429, "") if number == 1 else None
    ask()
    monkeypatch.setattr(config, "GOOGLE_AUTOCOMPLETE_FALLBACK_EXITS", ())
    ask()
    assert made(exits) == (2, 1)


def test_the_gateway_as_the_configured_exit(exits, monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_AUTOCOMPLETE_EXIT", "gateway")
    ask()
    assert made(exits) == (0, 1)


# ---- the rest and the return -----------------------------------------------------------

def test_the_own_address_rests_for_the_knobs_seconds(exits):
    exits["direct"].refuses = lambda url, number: Response(429, "") if number == 1 else None
    ask()
    exits["clock"][0] += REST - 1
    for _ in range(5):
        ask()
    assert made(exits) == (1, 6)
    exits["clock"][0] += 1
    ask()
    assert made(exits) == (2, 6)                    # the rest is over: the own address is tried again
    for _ in range(3):
        ask()
    assert made(exits) == (5, 6)                    # and answered: every call is back on it


def test_one_call_at_a_time_tries_the_own_address_again(exits):
    exits["direct"].refuses = lambda url, number: Response(429, "") if number == 1 else None
    ask()
    exits["clock"][0] += REST
    during = []

    def while_the_first_is_under_way(url, number):
        if not during:
            during.append(True)
            ask("tea")                              # another call, made before the first one is answered
            during.append(made(exits))
        return None
    exits["direct"].refuses = while_the_first_is_under_way
    ask()
    assert during[1] == (2, 2)                      # it left through the gateway, the own address has the one call
    ask()
    assert made(exits) == (3, 2)


def test_an_own_address_that_still_refuses_rests_again(exits):
    exits["direct"].refuses = lambda url, number: Response(429, "")
    ask()
    for n in range(1, 4):
        exits["clock"][0] += REST
        ask()
        ask()
        assert made(exits) == (1 + n, 1 + 2 * n)    # one refused try per rest, and no failed answer


def test_a_try_of_the_own_address_that_never_ends_is_followed_by_another(exits):
    exits["direct"].refuses = lambda url, number: Response(429, "") if number == 1 else TimeoutError("slow")
    ask()
    exits["clock"][0] += REST
    with pytest.raises(fetch.GoogleAutocompleteUpstreamError):
        ask()
    own = len(exits["direct"].calls)
    ask()
    assert len(exits["direct"].calls) == own        # the others stay on the gateway meanwhile
    exits["clock"][0] += fetch.TIMEOUT
    exits["direct"].refuses = lambda url, number: None
    ask()
    ask()
    assert len(exits["direct"].calls) == own + 2


def test_an_answer_on_its_way_when_the_switch_came_does_not_end_the_rest(exits):
    """One call is refused while another, sent before it, is still being answered by the own address."""
    def slow(url, number):
        if number == 1:
            exits["direct"].refuses = lambda url, number: Response(429, "")
            ask("tea")                              # refused, then answered by the gateway: the rest begins
        return None
    exits["direct"].refuses = slow
    ask()
    assert made(exits) == (2, 1)
    ask()
    assert made(exits) == (2, 2)


def test_the_log_has_one_line_per_rest_and_one_for_the_return(exits, capsys):
    exits["direct"].refuses = lambda url, number: Response(429, "")
    for _ in range(3):
        ask()
    exits["clock"][0] += REST
    ask()
    exits["clock"][0] += REST
    exits["direct"].refuses = lambda url, number: None
    ask()
    lines = [line for line in capsys.readouterr().out.splitlines() if line.startswith("google-autocomplete:")]
    assert lines == [f"google-autocomplete: exit 'direct' refused, calls on 'gateway' for {REST} s"] * 2 + [
        "google-autocomplete: exit 'direct' answers again"]


# ---- sessions ------------------------------------------------------------------------

def test_a_thread_keeps_one_session_per_exit(monkeypatch):
    built = []

    class Session:
        def __init__(self, exit):
            self.exit, self.closed = exit, False
            built.append(self)

        def close(self):
            self.closed = True
    monkeypatch.setattr(egress, "exit_session", lambda exit, impersonate: Session((exit, impersonate)))
    monkeypatch.setattr(fetch, "_local", threading.local())
    own, gateway = fetch._session("direct"), fetch._session("gateway")
    assert own.exit == ("direct", fetch.IMPERSONATE) and gateway.exit == ("gateway", fetch.IMPERSONATE)
    assert fetch._session("direct") is own and fetch._session("gateway") is gateway and len(built) == 2
    fetch._drop_session("direct")
    assert own.closed and not gateway.closed
    assert fetch._session("direct") is not own and fetch._session("gateway") is gateway


# ---- an answer made of many calls ------------------------------------------------------

LOOKUPS = 27
CALLS = 2 * LOOKUPS


def keywords():
    return api._keywords_suggestions("tea", ["alphabet"], "web", "US", "en")


@pytest.fixture
def whole(exits):
    """The answer when nothing is refused, and a fresh start."""
    answer = keywords()
    assert made(exits) == (CALLS, 0) and answer[1] is True and answer[0]["count"] == 3 * LOOKUPS
    for exit in ("direct", "gateway"):
        exits[exit].calls.clear()
        exits[exit].answered.clear()
    return answer


def answered_once(exits):
    """Every call of the answer was answered, and by one exit only."""
    times = collections.Counter(exits["direct"].answered + exits["gateway"].answered)
    return len(times) == CALLS and set(times.values()) == {1}


def test_an_address_refused_in_the_middle_of_a_keyword_run(exits, whole):
    exits["direct"].refuses = lambda url, number: Response(429, "") if number > 20 else None
    assert keywords() == whole                                          # the same rows in the same order, none twice
    assert answered_once(exits) and len(exits["direct"].answered) == 20
    own, gateway = made(exits)
    assert gateway == CALLS - 20                                        # one gateway request per call that was left
    assert 20 < own <= CALLS                                            # no call was refused twice


def test_an_address_refused_from_the_first_call_on(exits, whole, capsys):
    together = threading.Barrier(4)

    def refuses_the_first_four_at_once(url, number):
        if number <= 4:
            together.wait(timeout=10)
        return Response(302, "")
    exits["direct"].refuses = refuses_the_first_four_at_once
    assert keywords() == whole and answered_once(exits)
    own, gateway = made(exits)
    assert gateway == CALLS and 4 <= own <= CALLS
    assert capsys.readouterr().out.count("google-autocomplete: exit") == 1          # one line, however many were refused
    exits["direct"].calls.clear()
    exits["gateway"].calls.clear()
    assert keywords() == whole
    assert made(exits) == (0, CALLS)                                    # the next answer does not ask it at all


@pytest.mark.parametrize("every", [2, 3, 7])
def test_calls_refused_here_and_there(exits, whole, every):
    exits["direct"].refuses = lambda url, number: Response(200, CAPTCHA_PAGE) if number % every == 0 else None
    assert keywords() == whole and answered_once(exits)
    assert sum(made(exits)) <= 2 * CALLS


def test_a_gateway_that_fails_a_call_once(exits, whole):
    failed = set()

    def fails_once(url, number):
        if url in failed or not any(f"q=tea%20{letter}&" in url for letter in "aeiou"):
            return None
        failed.add(url)
        return Response(429, "") if "client=chrome" in url else TimeoutError("slow")
    exits["direct"].refuses = lambda url, number: Response(429, "")
    exits["gateway"].refuses = fails_once
    assert keywords() == whole and answered_once(exits) and len(failed) == 10
    tries = collections.Counter(exits["direct"].calls + exits["gateway"].calls)
    assert max(tries.values()) <= config.MAX_RETRIES
    assert len(exits["gateway"].calls) == CALLS + 10


def test_the_return_in_the_middle_of_a_keyword_run(exits, whole):
    exits["direct"].refuses = lambda url, number: Response(429, "")
    ask()
    exits["direct"].refuses = lambda url, number: None
    exits["clock"][0] += REST
    for exit in ("direct", "gateway"):
        exits[exit].calls.clear()
        exits[exit].answered.clear()
    assert keywords() == whole and answered_once(exits)
    assert len(exits["direct"].answered) >= 1 and sum(made(exits)) == CALLS


def test_a_box_every_exit_refuses_fails_the_answer_within_the_cap(exits, whole):
    refuse = lambda url, number: Response(429, "") if "client=gws-wiz&" in url else None  # noqa: E731
    exits["direct"].refuses = exits["gateway"].refuses = refuse
    with pytest.raises(fetch.GoogleAutocompleteBlocked):
        keywords()
    api._pool.shutdown(wait=True)                                       # the calls left behind are over
    tries = collections.Counter(exits["direct"].calls + exits["gateway"].calls)
    assert max(tries.values()) <= config.MAX_RETRIES
    assert len(exits["gateway"].calls) <= config.MAX_RETRIES * CALLS


def test_an_address_bar_every_exit_refuses_costs_its_own_rows_only(exits, whole, monkeypatch):
    refuse = lambda url, number: Response(429, "") if "q=tea%20k&" in url and "client=chrome" in url else None  # noqa: E731
    exits["direct"].refuses = exits["gateway"].refuses = refuse
    kept = []

    def cached_call(namespace, data, fn, ttl):
        answer = fn(**data)
        kept.append(ttl(data, answer))
        return answer
    monkeypatch.setattr(api, "cached_call", cached_call)
    answer = api.keywords_suggestions(query="tea", expand=["alphabet"], source="web", country="US", language="en")
    assert kept == [ttl.PARTIAL_CACHE]
    missing = [row["text"] for row in whole[0]["suggestions"] if row["text"] not in {r["text"] for r in answer["suggestions"]}]
    assert missing == ["tea k bar"] and answer["count"] == whole[0]["count"] - 1


def test_every_endpoint_has_the_fallback(exits):
    exits["direct"].refuses = lambda url, number: Response(403, "")
    exits["gateway"].refuses = lambda url, number: None
    assert fetch.fetch_address_bar("coffee", "web", "US", "en", 6)[1][0] == "coffee one"
    assert fetch.fetch_trending("US", "en") and fetch.fetch_related("coffee", "US", "en") and fetch.fetch_places("coffee", "US", "en")
    assert made(exits) == (1, 4)


# ---- the knob --------------------------------------------------------------------------

@hosted_only
def test_the_knob_names_the_gateway_for_a_few_minutes():
    assert config.GOOGLE_AUTOCOMPLETE_EXIT == "direct"
    for exit, seconds in config.GOOGLE_AUTOCOMPLETE_FALLBACK_EXITS:
        assert egress.gateway_country(exit) or egress.exit_proxy(exit)        # an exit every scraper's knob may name
        assert 60 <= seconds <= 3600
