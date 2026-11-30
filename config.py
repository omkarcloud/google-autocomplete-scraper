"""Configuration for the Google Autocomplete Scraper. Everything can be set with an environment
variable; the defaults work out of the box.

    PORT                        port the API listens on (default 8000)
    GOOGLE_AUTOCOMPLETE_PROXY   proxy URL for every request, e.g. http://user:pass@host:port
                                (default: none, requests go out from your own connection).
                                No browser and no proxy needed: your own connection is all
                                it takes. Set a proxy only if your IP ever gets blocked.

Everything else below is a plain constant with a working default.
"""
import os

PORT = int(os.environ.get("PORT", "8000"))

GOOGLE_AUTOCOMPLETE_PROXY = os.environ.get("GOOGLE_AUTOCOMPLETE_PROXY") or None


# ---- what the code reads off config: defaults for a direct run ----
GOOGLE_AUTOCOMPLETE_ENTITY_IDS = True            # return the Knowledge Graph ID, Maps feature ID and place ID a row carries
GOOGLE_AUTOCOMPLETE_EXIT = GOOGLE_AUTOCOMPLETE_PROXY      # the exit every session leaves through: your proxy, or direct
GOOGLE_AUTOCOMPLETE_RELEVANCE = True             # also ask the browser's address bar: the relevance scores and its own searches (one more call per lookup)
GOOGLE_AUTOCOMPLETE_TRENDING_CALL_GAP = 1.0      # seconds between two trending calls (sooner, Google repeats the same ten searches)
GOOGLE_AUTOCOMPLETE_TRENDING_MAX_CALLS = 8       # at most this many trending calls are merged into one answer (Google gives ten a call)
GOOGLE_AUTOCOMPLETE_WORKERS = 24                 # how many calls of one answer run side by side
MAX_RETRIES = 3                                  # tries per call before giving up
RETRY_BACKOFF = 2                                # seconds before the next try, multiplied by the number of tries made


# ---- added by the sync: defaults for a direct run ----
GOOGLE_AUTOCOMPLETE_FALLBACK_EXITS = ()
