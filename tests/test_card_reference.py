"""
The Hatball Fork reference (docs/reference/hatball/, written by tools/fetch_hatball.py) parses, its rulings are
well-formed, and tools/card.py finds a card's text and its rulings in it. See docs/reference/hatball/README.md.
"""
import tests  # noqa: F401  (isolates APPDATA first)

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import card  # noqa: E402

REFERENCE = ROOT / 'docs' / 'reference' / 'hatball'
FILES = ['cards', 'rulings', 'rulings-updated', 'rules', 'sections', 'keywords', 'themes']


class HatballReferenceTest(unittest.TestCase):
    def test_every_file_parses(self):
        for name in FILES:
            with self.subTest(file=name):
                data = json.loads((REFERENCE / f'{name}.json').read_text(encoding='utf-8'))
                self.assertTrue(data)

    def test_rulings_are_lists_of_text(self):
        rulings = json.loads((REFERENCE / 'rulings.json').read_text(encoding='utf-8'))
        self.assertGreater(len(rulings), 100)
        for name, texts in rulings.items():
            with self.subTest(card=name):
                self.assertTrue(name.strip())
                self.assertIsInstance(texts, list)
                self.assertTrue(texts)
                for text in texts:
                    self.assertIsInstance(text, str)
                    self.assertTrue(text.strip())

    def test_lookup_finds_card_text_and_rulings(self):
        results = card.lookup('black prism')
        self.assertEqual([result['name'] for result in results], ['Black Prism'])
        texts = [row['text'] for row in results[0]['cards']]
        self.assertTrue(any('cast it on all of them' in text for text in texts), texts)
        self.assertTrue(results[0]['rulings'])

    def test_lookup_finds_rulings_for_aon(self):
        results = card.lookup('Aon')
        self.assertEqual([result['name'] for result in results], ['Aon'])
        self.assertTrue(results[0]['rulings'])
        self.assertTrue(results[0]['cards'])

    def test_lookup_ignores_case_spaces_and_punctuation(self):
        self.assertEqual(card.lookup('BLACK-PRISM')[0]['name'], 'Black Prism')
        self.assertEqual(card.lookup('zzz-no-such-card'), [])


if __name__ == '__main__':
    unittest.main()
