"""Use the scraper straight from Python, no server needed.

    python main.py

Each call validates its params with the same schema the API uses (so the
defaults apply) and returns the same JSON the API does, except that a list
keeps its `pagination` block instead of next / previous links. The results
are written to output/*.json.
"""
import json
import os

from google_autocomplete import api, schemas
from schema_fields import load_query

os.makedirs("output", exist_ok=True)


def run(schema_cls, impl, **params):
    data, error = load_query(schema_cls, {k: str(v) for k, v in params.items()})
    if error:
        raise ValueError(error)
    return impl(**data)


def save(name, data):
    path = os.path.join("output", name)
    with open(path, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"saved {path}")


if __name__ == "__main__":
    # what Google's search box suggests for "tesla": text, type, relevance, the entity with its photo
    # (source="youtube" or another box asks that one instead)
    save("search_suggestions.json", run(schemas.SuggestionsSchema, api.search_suggestions, query="tesla"))

    # one keyword followed by every letter a to z: hundreds of long-tail keywords, each with the added letter
    # (expand="alphabet,numbers,questions,prepositions,comparisons" runs all five expansions)
    save("keywords_suggestions.json", run(schemas.KeywordsSchema, api.keywords_suggestions, query="running shoes"))

    # the searches Google relates to "nvidia", in Google's order, with the people and companies among them
    save("search_related.json", run(schemas.RelatedSchema, api.search_related, query="nvidia"))

    # what people in Germany search on Google right now (the language follows the country)
    save("search_trending.json", run(schemas.TrendingSchema, api.search_trending, country="DE"))

    # what the Google Maps box suggests for "golden gate bridge": addresses, coordinates, place IDs
    # (location="51.5074,-0.1278" opens the map on London instead)
    save("places_suggestions.json", run(schemas.PlacesSchema, api.places_suggestions, query="golden gate bridge"))
