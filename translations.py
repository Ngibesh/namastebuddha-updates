"""Language loader with safe English fallback.

A malformed locale file must never crash the application. Missing keys fall back
to English, then to the key itself.
"""
import json
import os
import sys


def _base_dir():
    return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


class Lang:
    def __init__(self, lang="en"):
        self.lang = lang
        self.data = {}
        self.fallback = {}
        self.load()

    def _read(self, lang_code):
        path = os.path.join(_base_dir(), "lang", f"{lang_code}.json")
        if not os.path.exists(path):
            return {}
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def load(self):
        self.fallback = self._read("en")
        if self.lang == "en":
            self.data = dict(self.fallback)
        else:
            target = self._read(self.lang)
            self.data = dict(self.fallback)
            self.data.update(target)

    def get(self, key, default=None):
        if key in self.data:
            return self.data[key]
        if key in self.fallback:
            return self.fallback[key]
        return default if default is not None else key

    def switch(self, lang):
        self.lang = lang or "en"
        self.load()
