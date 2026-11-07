import json, os, sys

class Lang:
    def __init__(self, lang="en"):
        self.lang = lang
        self.data = {}
        self.load()

    def load(self):
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        path = os.path.join(base, "lang", f"{self.lang}.json")
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                self.data = json.load(f)

    def get(self, key, default=None):
        return self.data.get(key, default or key)

    def switch(self, lang):
        self.lang = lang
        self.load()
