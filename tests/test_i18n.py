"""Ensure shipped dictionaries cover built-in UI text without touching user data."""
import json
import re
import unittest
from html.parser import HTMLParser
from pathlib import Path
from agentdesk.workspace import BUILTIN_ROLES, builtin_workflow
from agentdesk.orchestration import PROFILES

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "agentdesk" / "static"
CYR = re.compile(r"[А-Яа-яЁё]")

class StaticLabels(HTMLParser):
    def __init__(self):
        super().__init__()
        self.labels = set()
        self.skip = 0

    def add(self, value):
        value = (value or "").strip()
        if CYR.search(value):
            self.labels.add(value)

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.skip += 1
        for key, value in attrs:
            if key in {"title", "aria-label", "placeholder"}:
                self.add(value)

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip and data.strip() not in {"Русский", "Language / Язык"}:
            self.add(data)

class LocalizationTests(unittest.TestCase):
    def setUp(self):
        source = (STATIC / "i18n-en.js").read_text()
        self.english = json.loads(re.search(r"Object\.freeze\((\{.*\})\);", source, re.S)[1])

    def test_dictionary_translates_static_html(self):
        for file in ("index.html", "worktrees.html"):
            with self.subTest(file=file):
                source = (STATIC / file).read_text()
                parser = StaticLabels()
                parser.feed(source)
                self.assertEqual(parser.labels - self.english.keys(), set())
                self.assertLess(source.index("/i18n-en.js"), source.index("/i18n.js"))
                self.assertIn("data-desk-language", source)

    def test_builtin_labels(self):
        values = {a[k] for a in BUILTIN_ROLES for k in ("title", "description")}
        workflow = builtin_workflow()
        values.add(workflow["name"])
        values |= {s[k] for s in workflow["steps"] for k in ("title", "deliverable")}
        for profile in PROFILES.values():
            values |= {s for s in profile if isinstance(s, str) and CYR.search(s)}
        self.assertEqual(values - self.english.keys(), set())

    def test_values_are_nonempty_english(self):
        for key, value in self.english.items():
            self.assertTrue(value.strip(), key)
            self.assertIsNone(CYR.search(value), key)
