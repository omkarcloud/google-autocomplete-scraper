"""Marshmallow request schemas for every /google-autocomplete/* route.

ONE param per input:

    query      the text in the search box. On search/suggestions it is taken
               as typed: a space at its end is kept ("coffee " asks for the
               next word, "coffee" for longer words too). 100 characters at
               most, the site's own limit.
    source     which of Google's boxes: web, images, news, videos, shopping,
               youtube
    cursor     where the caret is in the text (0 = before it); web, images,
               news and videos only, the boxes whose answer it changes
    expand     the keyword expansions to run, comma-separated
    location   "latitude,longitude" OR a Google Maps link that carries a map
               position
    country    ISO-2, sent as Google's `gl` (default US); on
               places/suggestions also where the map opens without a location
    language   ISO 639-1 or a locale tag, sent as `hl` (default en; on
               search/trending the country's own language)

A value the site would ignore is refused here: an unknown source or
expansion, a cursor on a box that does not read it, a cursor past the end of
the text.
"""
from marshmallow import ValidationError, fields, pre_load, validate, validates_schema

from google_autocomplete import refs
from schema_fields import (BaseSchema, ChoiceField, CommaListField, CountryCodeField, LanguageCodeField, LimitField,
                           QueryField, RefField)

DEFAULT_COUNTRY = "US"
DEFAULT_LANGUAGE = "en"
MAX_TRENDING_LIMIT = 50
DEFAULT_TRENDING_LIMIT = 20


class TypedTextField(fields.String):
    """The text as typed into a search box: runs of whitespace collapsed and
    the start trimmed, but ONE space at the end kept, since the site answers
    "coffee " and "coffee" differently. Required, 100 characters at most."""

    def __init__(self, max_length=refs.MAX_QUERY_LENGTH, **kwargs):
        kwargs.setdefault("required", True)
        super().__init__(**kwargs)
        self.max_length = max_length

    def _deserialize(self, value, attr, data, **kwargs):
        value = super()._deserialize(value, attr, data, **kwargs)
        text = " ".join(value.split())
        if not text:
            raise ValidationError("Must not be empty.")
        if value[-1:].isspace():
            text += " "
        if len(text) > self.max_length:
            raise ValidationError(f"Longer than maximum length {self.max_length}.")
        return text


class LocationField(RefField):
    """'40.7128,-74.0060' or a Google Maps link with a map position ->
    (latitude, longitude)."""
    resolver = staticmethod(refs.resolve_location)


class CursorField(fields.Integer):
    """The caret's position in the text, 0 or more. Optional."""

    def __init__(self, **kwargs):
        kwargs.setdefault("load_default", None)
        kwargs.setdefault("validate", validate.Range(min=0, max=refs.MAX_QUERY_LENGTH))
        super().__init__(strict=False, **kwargs)


class _Localized(BaseSchema):
    country = CountryCodeField(load_default=DEFAULT_COUNTRY, metadata={
        "description": "Country whose suggestions to return, ISO-2 (US, GB, DE, IN). Default US."})
    language = LanguageCodeField(load_default=DEFAULT_LANGUAGE, metadata={
        "description": "Language of the suggestions, ISO 639-1 (en, de) or a locale (pt-BR, zh-TW). Default en."})

    @pre_load
    def empty_is_absent(self, data, **kwargs):
        """An optional param sent empty (`cursor=`, `country=`: a form that
        sends every field) is the absent param, so it keeps its default. A
        required param sent empty is still refused."""
        required = {field.data_key or name for name, field in self.fields.items() if field.required}
        return {key: value for key, value in data.items()
                if key in required or not (isinstance(value, str) and not value.strip())}


class SuggestionsSchema(_Localized):
    query = TypedTextField(metadata={
        "description": "The text typed so far (\"coffee m\"). A space at the end is kept: \"coffee \" asks for the next word. "
                       "100 characters at most."})
    source = ChoiceField(list(refs.SOURCES), load_default=refs.DEFAULT_SOURCE, metadata={
        "description": "Which Google search box to ask: web (default), images, news, videos, shopping, youtube."})
    cursor = CursorField(metadata={
        "description": "Where the caret is in the text: 0 puts words in front of it (\"ninja coffee machine\"), a position "
                       "inside it fills that gap. Default: the end of the text. For web, images, news and videos."})

    @validates_schema
    def check_cursor(self, data, **kwargs):
        cursor = data.get("cursor")
        if cursor is None:
            return
        if data.get("source") not in refs.CURSOR_SOURCES:
            raise ValidationError(f"The {data.get('source')} box answers the same for every caret position; "
                                  f"cursor works with: {', '.join(refs.CURSOR_SOURCES)}.", "cursor")
        if cursor > len(data.get("query") or ""):
            raise ValidationError("Past the end of the query.", "cursor")


class KeywordsSchema(_Localized):
    query = QueryField(max_length=refs.MAX_KEYWORD_QUERY_LENGTH, metadata={
        "description": f"The seed keyword (\"coffee\"). {refs.MAX_KEYWORD_QUERY_LENGTH} characters at most."})
    expand = CommaListField(allowed=list(refs.EXPANSIONS), upper=False, max_items=len(refs.EXPANSIONS), metadata={
        "description": "Expansions to run, comma-separated: alphabet (query a ... query z; default), numbers (query 0 ... 9), "
                       "questions (how query, why query, ...), prepositions (query for, query with, ...), "
                       "comparisons (query vs, query or, ...)."})
    source = ChoiceField(list(refs.SOURCES), load_default=refs.DEFAULT_SOURCE, metadata={
        "description": "Which Google search box to ask: web (default), images, news, videos, shopping, youtube."})


class TrendingSchema(_Localized):
    language = LanguageCodeField(metadata={
        "description": "Language of the list, ISO 639-1 or a locale. Default: the country's own language, the one Google "
                       "keeps its trending searches in."})
    limit = LimitField(default=DEFAULT_TRENDING_LIMIT, max_size=MAX_TRENDING_LIMIT, metadata={
        "description": f"How many trending searches to return, 1 to {MAX_TRENDING_LIMIT}. Default {DEFAULT_TRENDING_LIMIT}."})


class RelatedSchema(_Localized):
    query = QueryField(max_length=refs.MAX_QUERY_LENGTH, metadata={
        "description": "The search whose related searches to return (\"iphone 17\"). 100 characters at most."})


class PlacesSchema(_Localized):
    query = QueryField(max_length=refs.MAX_QUERY_LENGTH, metadata={
        "description": "The text typed into the Google Maps box (\"pizza\", \"350 fifth ave\"). 100 characters at most."})
    location = LocationField(required=False, load_default=None, metadata={
        "description": "Where the map is centred: \"latitude,longitude\" (40.7128,-74.0060) or a Google Maps link with a map "
                       "position. Places near it come first. Default: the largest city of the country."})
    country = CountryCodeField(load_default=DEFAULT_COUNTRY, metadata={
        "description": "Country to find places in when no location is given, ISO-2 (US, GB, DE, IN): the map opens on its largest "
                       "city. Default US."})
