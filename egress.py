"""The network helpers the google_autocomplete module needs. Requests go out from your own
connection, or through the proxy config.py names; there is no exit policy
here, so every session is a plain curl_cffi session."""

ACCEPT_LANGUAGE = "en-US,en;q=0.9"

# The languages a browser set up in each country announces. A country's trending
# searches are asked in the first one (google_autocomplete/fetch.py, language_of).
COUNTRY_LANGUAGES = {
    "us": "en-US,en;q=0.9",
    "gb": "en-GB,en;q=0.9",
    "au": "en-AU,en;q=0.9",
    "ca": "en-CA,en;q=0.9,fr-CA;q=0.8",
    "nz": "en-NZ,en;q=0.9",
    "ie": "en-IE,en;q=0.9",
    "za": "en-ZA,en;q=0.9",
    "in": "en-IN,en-GB;q=0.9,en-US;q=0.8,en;q=0.7",
    "sg": "en-SG,en-GB;q=0.9,en-US;q=0.8,en;q=0.7",
    "ph": "en-PH,en;q=0.9,fil;q=0.8",
    "my": "ms-MY,ms;q=0.9,en-MY;q=0.8,en;q=0.7",
    "de": "de-DE,de;q=0.9,en-US;q=0.8,en;q=0.7",
    "at": "de-AT,de;q=0.9,en-US;q=0.8,en;q=0.7",
    "ch": "de-CH,de;q=0.9,en-US;q=0.8,en;q=0.7",
    "fr": "fr-FR,fr;q=0.9,en-US;q=0.8,en;q=0.7",
    "be": "nl-BE,nl;q=0.9,fr;q=0.8,en-US;q=0.7,en;q=0.6",
    "nl": "nl-NL,nl;q=0.9,en-US;q=0.8,en;q=0.7",
    "es": "es-ES,es;q=0.9,en-US;q=0.8,en;q=0.7",
    "it": "it-IT,it;q=0.9,en-US;q=0.8,en;q=0.7",
    "pt": "pt-PT,pt;q=0.9,en-US;q=0.8,en;q=0.7",
    "pl": "pl-PL,pl;q=0.9,en-US;q=0.8,en;q=0.7",
    "ru": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
    "cz": "cs-CZ,cs;q=0.9,en-US;q=0.8,en;q=0.7",
    "sk": "sk-SK,sk;q=0.9,cs;q=0.8,en-US;q=0.7,en;q=0.6",
    "se": "sv-SE,sv;q=0.9,en-US;q=0.8,en;q=0.7",
    "br": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
    "mx": "es-MX,es;q=0.9,en-US;q=0.8,en;q=0.7",
    "th": "th-TH,th;q=0.9,en-US;q=0.8,en;q=0.7",
    "vn": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
    "id": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
    "tw": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
    "jp": "ja-JP,ja;q=0.9,en-US;q=0.8,en;q=0.7",
    "kr": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
}
# every other country, grouped by the language its browsers are usually set to
_LOCAL_LANGUAGE = {
    "ar": "ae bh eg eh iq jo kw lb ly mr om ps qa sa sd sy ye",
    "fr": "bf bi bj bl cd cf cg ci cm dj dz ga gf gn gp ht km lu ma mc mf mg ml mq nc ne pf pm re sn td tf tg tn wf yt",
    "es": "ar bo cl co cr cu do ec gq gt hn ni pa pe pr py sv uy ve",
    "pt": "ao cv gw mz st tl",
    "nl": "an aw bq cw sr sx",
    "ru": "by kg kz tj tm uz",
    "zh": "cn hk mo",
    "el": "cy gr",
    "da": "dk fo gl",
    "nb": "bv no sj",
    "sq": "al xk",
    "ro": "md ro",
    "sr": "cs me rs",
    "fa": "af ir",
    "de": "li", "it": "sm va", "ca": "ad", "sv": "ax", "ms": "bn", "ko": "kp",
    "tr": "tr", "uk": "ua", "he": "il", "hu": "hu", "fi": "fi", "is": "is",
    "et": "ee", "lv": "lv", "lt": "lt", "bg": "bg", "hr": "hr", "sl": "si",
    "bs": "ba", "mk": "mk", "ka": "ge", "hy": "am", "az": "az", "mn": "mn",
    "bn": "bd", "my": "mm", "km": "kh", "lo": "la", "am": "et", "so": "so",
    "sw": "tz",
    "en": "ag ai aq as bb bm bs bt bw bz cc ck cx dm er fj fk fm gd gg gh gi gm gs gu gy hm im io "
          "je jm ke ki kn ky lc lk lr ls mh mp ms mt mu mv mw na nf ng np nr nu pg pk pn pw rw sb sc "
          "sh sl ss sz tc tk to tt tv ug um vc vg vi vu ws zm zw",
}
for _lang, _codes in _LOCAL_LANGUAGE.items():
    for _cc in _codes.split():
        COUNTRY_LANGUAGES.setdefault(_cc, f"en-{_cc.upper()},en;q=0.9" if _lang == "en" else
                                     f"{_lang}-{_cc.upper()},{_lang};q=0.9,en-US;q=0.8,en;q=0.7")


def site_accept_language(site=None):
    return ACCEPT_LANGUAGE


def accept_language(proxy=None, country=None):
    """The languages of `country`, or the site's own when no country is named."""
    if not country:
        return ACCEPT_LANGUAGE
    return COUNTRY_LANGUAGES.get(country.lower()) or f"en-{country.upper()},en;q=0.9"


def gateway_country(exit=None):
    return None


def exit_country(proxy=None):
    return None


def exit_proxy(exit=None):
    return exit if exit and "://" in str(exit) else None


def accept_header(languages):
    """The Accept-Language Chrome builds from a list of languages: the first
    tag bare, then q=0.9, 0.8, ... down to 0.1 ("en-US,en;q=0.9")."""
    tags = [t.strip() for t in (languages.split(",") if isinstance(languages, str) else languages or []) if t and t.strip()]
    if not tags:
        return None
    return ",".join(t if i == 0 else f"{t};q={max(1, 10 - i) / 10:.1f}" for i, t in enumerate(tags))


def new_session(exit=None, impersonate="chrome", **kw):
    from curl_cffi import requests as curl
    sess = curl.Session(impersonate=impersonate, **kw)
    proxy = exit_proxy(exit)
    if proxy:
        sess.proxies = {"http": proxy, "https": proxy}
    return sess


def exit_session(exit=None, impersonate="chrome", **kw):
    return new_session(exit, impersonate, **kw)
