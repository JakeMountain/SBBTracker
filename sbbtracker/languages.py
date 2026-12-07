import importlib

from sbbtracker import settings

from sbbtracker.lang import *

lang = settings.get(settings.language, "en")

try:
    lang_module = importlib.import_module(f".lang_{lang}", package="sbbtracker.lang")
except ImportError:
    # a language this version doesn't have (a settings file from another version): don't fail to start over it
    lang_module = importlib.import_module(".lang_en", package="sbbtracker.lang")

lang_dict = getattr(lang_module, "lang")


def tr(s):
    """
    Translates a string base on the current
    @param s: input string to translate
    @return: return the translation if it exists, otherwise return the input
    """
    translated = s
    if s in lang_dict:
        translated = lang_dict[s]
        if not translated:
            translated = s
    return translated


available_languages = {
    "English": "en",
    "Japanese": "jp"
}
