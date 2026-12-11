"""
@gsireesh
"""

import os
import pathlib
import tempfile
import unittest
from typing import List, Tuple

from papermage.magelib import Box, Document, Entity, Span
from papermage.parsers.grobid_reading_order_parser import GrobidReadingOrderParser

FIXTURES = pathlib.Path(__file__).parent.parent / "fixtures"

# One 100 x 100 pt page, so Grobid coords divided by 100 are the relative box.
TEI = """<?xml version="1.0" encoding="UTF-8"?>
<TEI xmlns="http://www.tei-c.org/ns/1.0">
  <teiHeader/>
  <facsimile><surface n="1" ulx="0.0" uly="0.0" lrx="100.0" lry="100.0"/></facsimile>
  <text>
    <body>
      <div><head n="1" coords="1,10,10,20,4">Intro</head>
        <p><s coords="1,10,20,20,6">Alpha beta.</s><s coords="1,32,20,20,6">Gamma <ref>delta</ref>.</s></p>
      </div>
      <div>
        <p><s coords="1,10,40,20,4">Epsilon.</s></p>
      </div>
      <div><head n="2" coords="1,10,50,20,4">Intro</head>
        <p><s coords="1,10,60,20,4">Zeta.</s></p>
        <p><s>No coordinates.</s></p>
      </div>
      <figure><figDesc><div><p><s coords="1,10,70,20,4">Caption.</s></p></div></figDesc></figure>
    </body>
  </text>
</TEI>
"""

# (text, l, t, w, h) in points; each inner list is a line.
LINES: List[List[Tuple[str, float, float, float, float]]] = [
    [("Intro", 10, 10, 8, 4)],
    [("Alpha", 10, 21, 8, 4), ("beta.", 19, 21, 8, 4), ("Gamma", 32, 21, 8, 4), ("delta.", 41, 21, 8, 4)],
    # Overlaps the bottom of the sentence boxes above, but its center is outside them.
    [("Stray", 10, 25, 8, 4)],
    [("Epsilon.", 10, 40, 10, 4)],
    [("Intro", 10, 50, 8, 4)],
    [("Zeta.", 10, 60, 8, 4)],
    [("Caption.", 10, 70, 10, 4)],
]


def make_doc() -> Document:
    symbols = ""
    tokens = []
    for i, line in enumerate(LINES):
        if i:
            symbols += "\n"
        for j, (text, l, t, w, h) in enumerate(line):
            if j:
                symbols += " "
            start = len(symbols)
            symbols += text
            tokens.append(
                Entity(spans=[Span(start, len(symbols))], boxes=[Box(l / 100, t / 100, w / 100, h / 100, page=0)])
            )
    doc = Document(symbols=symbols)
    doc.annotate_layer(name="tokens", entities=tokens)
    doc.annotate_layer(
        name="pages", entities=[Entity(spans=[Span(0, len(symbols))], boxes=[Box(0, 0, 1, 1, page=0)])]
    )
    return doc


class TestGrobidReadingOrderParser(unittest.TestCase):
    def setUp(self) -> None:
        self.doc = GrobidReadingOrderParser.parse_xml(TEI, make_doc())

    def test_sections_keyed_by_position(self):
        paragraphs = self.doc.reading_order_sections
        self.assertEqual(
            [
                (p.metadata.section_name, p.metadata.section_reading_order, p.metadata.paragraph_reading_order)
                for p in paragraphs
            ],
            [("Intro", 0, 0), (None, 1, 0), ("Intro", 2, 0)],
        )

    def test_headings_are_their_own_layer(self):
        headings = self.doc.sections
        self.assertEqual([h.text for h in headings], ["Intro", "Intro"])
        self.assertEqual([h.metadata.section_number for h in headings], ["1", "2"])
        self.assertEqual([h.metadata.section_reading_order for h in headings], [0, 2])
        for p in self.doc.reading_order_sections:
            self.assertNotIn("Intro", p.text)

    def test_paragraphs_from_sentence_boxes(self):
        self.assertEqual(
            [p.text for p in self.doc.reading_order_sections], ["Alpha beta. Gamma delta.", "Epsilon.", "Zeta."]
        )
        # adjacent sentences merge into one span
        self.assertEqual(len(self.doc.reading_order_sections[0].spans), 1)

    def test_no_stray_tokens(self):
        for layer in ("reading_order_sections", "sections", "sentences"):
            for entity in getattr(self.doc, layer):
                self.assertNotIn("Stray", entity.text)

    def test_sentences(self):
        sentences = self.doc.sentences
        self.assertEqual([s.text for s in sentences], ["Alpha beta.", "Gamma delta.", "Epsilon.", "Zeta."])
        self.assertEqual([s.metadata.sentence_reading_order for s in sentences], [0, 1, 0, 0])
        self.assertEqual(sentences[1].metadata.section_name, "Intro")

    def test_only_body_sections(self):
        for layer in ("reading_order_sections", "sentences"):
            self.assertNotIn("Caption.", [e.text for e in getattr(self.doc, layer)])

    def test_layers_do_not_share_tokens(self):
        claimed = set()
        for layer in ("reading_order_sections", "sections"):
            for entity in getattr(self.doc, layer):
                for token in entity.intersect_by_span("tokens"):
                    self.assertNotIn(token.spans[0].start, claimed)
                    claimed.add(token.spans[0].start)

    def test_round_trip(self):
        doc = Document.from_json(self.doc.to_json())
        self.assertEqual(
            [p.text for p in doc.reading_order_sections], [p.text for p in self.doc.reading_order_sections]
        )
        self.assertEqual(doc.sections[1].metadata.section_reading_order, 2)

    def test_requires_tokens(self):
        with self.assertRaises(ValueError):
            GrobidReadingOrderParser.parse_xml(TEI, Document(symbols="x"))


class TestGrobidReadingOrderParserClient(unittest.TestCase):
    def setUp(self) -> None:
        self.parser = GrobidReadingOrderParser(check_server=False)

    def test_writes_xml(self):
        self.parser.client.process_pdf = lambda **kwargs: (kwargs["pdf_file"], 200, TEI)
        with tempfile.TemporaryDirectory() as out:
            doc = self.parser.parse("paper.pdf", make_doc(), xml_out_dir=out)
            self.assertTrue(os.path.exists(os.path.join(out, "paper.xml")))
        self.assertEqual(len(doc.reading_order_sections), 3)

    def test_grobid_error_raises(self):
        self.parser.client.process_pdf = lambda **kwargs: (kwargs["pdf_file"], 500, "[GENERAL] error")
        with self.assertRaises(RuntimeError):
            self.parser.parse("paper.pdf", make_doc())


@unittest.skipUnless(os.environ.get("GROBID_URL"), "set GROBID_URL to run against a Grobid server")
class TestGrobidReadingOrderParserLive(unittest.TestCase):
    def test_fixture_pdf(self):
        from papermage.parsers import PDFPlumberParser

        pdf = str(FIXTURES / "2206.10883v3.pdf")
        doc = PDFPlumberParser().parse(pdf)
        GrobidReadingOrderParser(os.environ["GROBID_URL"]).parse(pdf, doc)

        self.assertGreater(len(doc.sections), 0)
        self.assertGreater(len(doc.reading_order_sections), len(doc.sections))
        self.assertGreaterEqual(len(doc.sentences), len(doc.reading_order_sections))
        orders = [
            (p.metadata.section_reading_order, p.metadata.paragraph_reading_order)
            for p in doc.reading_order_sections
        ]
        self.assertEqual(orders, sorted(orders))
