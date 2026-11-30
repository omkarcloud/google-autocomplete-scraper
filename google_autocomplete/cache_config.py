"""Cache TTL per /google-autocomplete/* endpoint (cache.py, keyed on the
validated params). Suggestions follow what people search: they shift with
the news and the season ("coffee open on thanksgiving"), not by the minute.
"""
from datetime import timedelta

# search/suggestions: a box's ten rows for a text; the long tail is stable for
# days, the head follows the day's searches
SUGGESTIONS_CACHE = timedelta(hours=6)
# keywords/suggestions: the same rows, 11 to 61 lookups merged; an expansion
# run is the expensive call, and keyword research is not read by the hour
KEYWORDS_CACHE = timedelta(hours=12)
# either of the two when the address bar's list is missing from the answer (its
# call failed): rows and scores are missing with it, so it is asked again soon
PARTIAL_CACHE = timedelta(minutes=10)
# search/trending: the day's trending searches; the list itself turns over
# through the day, and every call draws another ten of it
TRENDING_CACHE = timedelta(minutes=20)
# search/related: the searches related to one search; as stable as suggestions
RELATED_CACHE = timedelta(hours=6)
# places/suggestions: place names and addresses; places open and close over
# weeks
PLACES_CACHE = timedelta(hours=24)
