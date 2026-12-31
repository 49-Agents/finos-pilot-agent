"""Long text: cut into passages, found by words, never sent whole to the model."""

import json
import unittest

from server.data import ChatData, DataError, format_passages
from server.data.texts import CHUNK_CHARS, chunks, outline

NOTES = """# Sales notes

General remarks about the year.

## Europe

Insurance premiums rose in Europe after the storms. The team expects renewals to slow.

## Asia Pacific

Seven clients joined in Asia Pacific. Their mandates are mostly fixed income.
"""


def source(name, **extra):
    return {"kind": "widget", "name": name, "widget_id": name.lower().replace(" ", "_"), "input_args": {}, **extra}


def text_reply(text):
    return {"items": [{"content": text, "data_format": {"data_type": "object", "parse_as": "text"}}]}


class Chunking(unittest.TestCase):
    def test_passages_keep_their_headings(self):
        found = chunks(NOTES)
        self.assertEqual([heading for heading, _ in found],
                         ["Sales notes", "Sales notes > Europe", "Sales notes > Asia Pacific"])
        self.assertEqual(outline(NOTES), ["Sales notes", "Europe", "Asia Pacific"])

    def test_no_passage_is_longer_than_the_limit_and_no_word_is_lost(self):
        words = [f"word{i}" for i in range(2000)]
        text = " ".join(words[:700]) + ".\n\n" + ". ".join(words[700:900]) + ".\n\n" + " ".join(words[900:])
        found = chunks(text)
        self.assertTrue(all(len(body) <= CHUNK_CHARS + 2 for _, body in found))
        self.assertEqual(" ".join(body for _, body in found).replace(".", "").split(), words)

    def test_a_string_without_spaces_is_still_cut(self):
        self.assertEqual([len(body) for _, body in chunks("x" * 1500)], [700, 700, 100])


class Search(unittest.TestCase):
    def setUp(self):
        self.data = ChatData("chat")
        (self.card,) = self.data.ingest(text_reply(NOTES), source("Sales notes"))

    def test_the_card_of_a_short_text_holds_it_whole(self):
        self.assertEqual((self.card.table, self.card.sid, self.card.kind), ("d1", "S1", "text"))
        self.assertIn("full text:", self.card.text)
        self.assertIn("Their mandates are mostly fixed income.", self.card.text)

    def test_the_card_of_a_long_text_is_an_outline_and_the_first_lines(self):
        long = "# Report\n\n## Outlook\n\n" + "Markets were calm this quarter. " * 500 + "\n\n## Risks\n\nRates."
        (card,) = self.data.ingest(text_reply(long), source("Report"))
        self.assertLessEqual(len(card.text), 1500)
        self.assertIn("sections: Report; Outlook; Risks", card.text)
        self.assertIn("begins:", card.text)
        self.assertIn("search_text", card.text)

    def test_the_best_passage_comes_first_with_its_source(self):
        first = self.data.search("insurance premiums")[0]
        self.assertEqual((first.doc, first.sid, first.heading), ("d1", "S1", "Sales notes > Europe"))
        self.assertIn("premiums rose", first.text)
        shown = format_passages([first])
        self.assertTrue(shown.startswith("[S1] · d1 · Sales notes · Sales notes > Europe\n"))

    def test_plurals_accents_and_word_starts_match(self):
        self.data.ingest(text_reply("Die Prämie für Versicherungen stieg."), source("Deutsch"))
        self.assertEqual(self.data.search("premium")[0].doc, "d1")
        self.assertEqual(self.data.search("pramie")[0].doc, "d2")
        self.assertEqual(self.data.search("mandate")[0].doc, "d1")

    def test_the_words_of_a_question_are_enough(self):
        found = self.data.search("What did the clients in Asia do?")
        self.assertEqual(found[0].heading, "Sales notes > Asia Pacific")

    def test_no_query_can_break_the_search_syntax(self):
        for query in ('"', 'premiums AND OR NOT', "NEAR(a b)", "col:premiums", "*", "a-b -c ^d", "()", ""):
            with self.subTest(query=query):
                self.assertIsInstance(self.data.search(query), list)
        self.assertEqual(self.data.search("zebra unicorn"), [])
        self.assertEqual(format_passages([]), "No passage matches.")

    def test_within_a_text_or_a_source(self):
        self.data.ingest(text_reply("Premiums in the other document."), source("Other"))
        self.assertEqual({p.doc for p in self.data.search("premiums")}, {"d1", "d2"})
        self.assertEqual({p.doc for p in self.data.search("premiums", within="d2")}, {"d2"})
        self.assertEqual({p.doc for p in self.data.search("premiums", within=["S1"])}, {"d1"})
        with self.assertRaises(DataError) as caught:
            self.data.search("premiums", within="d9")
        self.assertIn("d1, d2", caught.exception.message)

    def test_long_cells_of_a_table_are_searched_with_their_row_title(self):
        news = [{"title": "Alder opens an office", "body": "The office has forty staff. " * 30},
                {"title": "Birchfield raises premiums", "body": "Premiums went up 4.5% this spring. " * 30}]
        (card,) = self.data.ingest({"items": [{"content": json.dumps(news)}]}, source("News"))
        found = self.data.search("forty staff", within=card.table)
        self.assertEqual((found[0].doc, found[0].row, found[0].heading), (card.table, 1, "Alder opens an office"))

    def test_the_result_of_a_search_stays_under_the_cap(self):
        for i in range(30):
            self.data.ingest(text_reply("Liquidity buffers matter. " * 25), source(f"Memo {i}"))
        found = self.data.search("liquidity buffers", limit=20)
        self.assertGreater(len(found), 3)
        self.assertLess(len(format_passages(found)), 6000)
        # Many short passages under long names: the headers count as well.
        for i in range(30):
            self.data.ingest(text_reply("Collateral."), source(f"A long name for the collateral memo number {i}" * 2))
        self.assertLess(len(format_passages(self.data.search("collateral", limit=20))), 6000)

    def test_reading_a_source_again_replaces_its_passages(self):
        self.data.ingest(text_reply("Nothing about weather any more."), source("Sales notes"))
        self.assertEqual(self.data.search("premiums"), [])
        self.assertEqual(len(self.data.search("weather")), 1)

    def test_numbers_of_found_passages_pass_the_check(self):
        self.data.ingest(text_reply("Intro. " * 300 + "\n\nThe fee is 37.5 basis points."), source("Terms"))
        self.assertEqual(len(self.data.ledger.check("The fee is 37.5 bps.")), 1)
        self.data.search("fee basis points")
        self.assertEqual(self.data.ledger.check("The fee is 37.5 bps."), [])


if __name__ == "__main__":
    unittest.main()
