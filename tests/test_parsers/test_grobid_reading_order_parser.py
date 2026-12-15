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


def make_doc(lines: List[List[Tuple[str, float, float, float, float]]] = LINES) -> Document:
    symbols = ""
    tokens = []
    for i, line in enumerate(lines):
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


def _inside(inner: Box, outer: Box, eps: float = 1e-9) -> bool:
    return (
        inner.page == outer.page
        and inner.l >= outer.l - eps
        and inner.t >= outer.t - eps
        and inner.l + inner.w <= outer.l + outer.w + eps
        and inner.t + inner.h <= outer.t + outer.h + eps
    )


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

    def test_paragraph_boxes_enclose_their_sentences(self):
        first = self.doc.reading_order_sections[0]
        # two sentences side by side on one line: one paragraph box around both
        (box,) = first.boxes
        for got, want in zip((box.l, box.t, box.w, box.h), (0.10, 0.20, 0.42, 0.06)):
            self.assertAlmostEqual(got, want)
        for paragraph in self.doc.reading_order_sections:
            for sentence in paragraph.intersect_by_span("sentences"):
                for box in sentence.boxes:
                    self.assertTrue(any(_inside(box, p) for p in paragraph.boxes))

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


# Header, a table, figures with and without a graphic box, a footnote, a formula, back matter and
# a reference, on one 100 x 100 pt page.
LAYOUT_TEI = """<?xml version="1.0" encoding="UTF-8"?>
<TEI xmlns="http://www.tei-c.org/ns/1.0">
  <teiHeader>
    <fileDesc>
      <titleStmt><title coords="1,10,2,20,4">Title</title></titleStmt>
      <sourceDesc><biblStruct><analytic>
        <author><persName coords="1,10,7,10,4"><surname>Ann</surname></persName>
          <affiliation key="aff0" coords="1,10,12,10,4">Uni</affiliation></author>
        <author><persName coords="1,25,7,10,4"><surname>Bob</surname></persName>
          <affiliation key="aff0" coords="1,10,12,10,4">Uni</affiliation></author>
      </analytic></biblStruct></sourceDesc>
    </fileDesc>
    <profileDesc><abstract><div><p><s coords="1,10,17,30,4">Abs text.</s></p></div></abstract></profileDesc>
  </teiHeader>
  <facsimile><surface n="1" ulx="0.0" uly="0.0" lrx="100.0" lry="100.0"/></facsimile>
  <text>
    <body>
      <div><head n="1" coords="1,10,22,20,4">Methods</head>
        <p><s coords="1,10,27,30,4">Body text.</s></p>
        <formula coords="1,10,81,30,4">x=y<label>(1)</label></formula>
      </div>
      <figure type="table" coords="1,10,32,80,20"><head>Table 1</head><label>1</label>
        <figDesc>Table 1: Results.</figDesc>
        <table coords="1,10,37,80,8"><row><cell>cell</cell><cell>cell</cell></row></table>
        <note coords="1,10,46,80,4">note.</note>
      </figure>
      <figure coords="1,10,55,30,4;1,50,55,40,10"><head>Fig. 2</head><label>2</label>
        <figDesc>Fig. 2.</figDesc><graphic coords="1,50,55,40,10" type="bitmap"/></figure>
      <figure coords="1,10,68,30,4"><head>Fig. 3</head><label>3</label><figDesc>Fig. 3.</figDesc></figure>
      <note place="foot" n="1" coords="1,10,75,30,4">foot.</note>
    </body>
    <back>
      <div type="acknowledgement"><div><head coords="1,10,87,30,4">Thanks</head>
        <p><s coords="1,40,87,30,4">We thank.</s></p></div></div>
      <div type="references"><listBibl>
        <biblStruct xml:id="b0" coords="1,10,93,40,4"><analytic><title level="a">Ref one</title></analytic></biblStruct>
      </listBibl></div>
    </back>
  </text>
</TEI>
"""

LAYOUT_LINES: List[List[Tuple[str, float, float, float, float]]] = [
    [("Title", 10, 2.5, 8, 3)],
    [("Ann", 10, 7.5, 6, 3), ("Bob", 25, 7.5, 6, 3)],
    [("Uni", 10, 12.5, 6, 3)],
    [("Abs", 10, 17.5, 6, 3), ("text.", 18, 17.5, 8, 3)],
    [("Methods", 10, 22.5, 12, 3)],
    [("Body", 10, 27.5, 6, 3), ("text.", 18, 27.5, 8, 3)],
    # inside the table's <figure> box, above its <table> box: the caption
    [("Table", 10, 33, 8, 3), ("1:", 19, 33, 4, 3), ("Results.", 24, 33, 12, 3)],
    [("cell", 10, 39, 6, 3), ("cell", 20, 39, 6, 3)],
    [("note.", 10, 47, 8, 3)],
    # "axis" is inside the figure's graphic box
    [("Fig.", 10, 55.5, 6, 3), ("2.", 17, 55.5, 4, 3), ("axis", 60, 58, 6, 3)],
    [("Fig.", 10, 68.5, 6, 3), ("3.", 17, 68.5, 4, 3)],
    [("foot.", 10, 75.5, 8, 3)],
    [("x=y", 10, 81.5, 6, 3), ("(1)", 30, 81.5, 5, 3)],
    [("Thanks", 10, 87.5, 10, 3), ("We", 41, 87.5, 4, 3), ("thank.", 46, 87.5, 8, 3)],
    [("Ref", 10, 93.5, 6, 3), ("one.", 17, 93.5, 6, 3)],
]

TEXT_FLOW_LAYERS = (
    "reading_order_sections",
    "sections",
    "captions",
    "footnotes",
    "equations",
    "titles",
    "authors",
    "affiliations",
    "bibliographies",
)


class TestGrobidLayout(unittest.TestCase):
    def setUp(self) -> None:
        self.doc = GrobidReadingOrderParser.parse_xml(LAYOUT_TEI, make_doc(LAYOUT_LINES))

    def texts(self, layer: str) -> List[str]:
        return [e.text for e in getattr(self.doc, layer)]

    def test_reading_order_covers_abstract_body_and_back(self):
        paragraphs = self.doc.reading_order_sections
        self.assertEqual([p.text for p in paragraphs], ["Abs text.", "Body text.", "We thank."])
        self.assertEqual(
            [(p.metadata.region, p.metadata.section_name, p.metadata.section_reading_order) for p in paragraphs],
            [("abstract", "Abstract", 0), ("body", "Methods", 1), ("acknowledgement", "Thanks", 2)],
        )
        self.assertEqual([h.metadata.region for h in self.doc.sections], ["body", "acknowledgement"])
        self.assertEqual(self.texts("abstracts"), ["Abs text."])

    def test_references_are_not_reading_order(self):
        self.assertNotIn("Ref one.", " ".join(self.texts("reading_order_sections")))
        self.assertEqual(self.texts("bibliographies"), ["Ref one."])
        self.assertEqual(self.doc.bibliographies[0].metadata.bib_id, "b0")
        self.assertEqual(self.doc.bibliographies[0].metadata.title, "Ref one")

    def test_header(self):
        self.assertEqual(self.texts("titles"), ["Title"])
        self.assertEqual(self.texts("authors"), ["Ann", "Bob"])
        self.assertEqual(self.texts("affiliations"), ["Uni"])  # listed under both authors, kept once

    def test_table(self):
        (table,) = self.doc.tables
        self.assertEqual(table.text, "cell cell")
        self.assertEqual(table.metadata.label, "1")
        self.assertEqual(table.metadata.caption, "Table 1: Results.")
        self.assertEqual(table.boxes, [Box(0.10, 0.37, 0.80, 0.08, page=0)])

    def test_captions_exclude_region_and_notes(self):
        self.assertEqual(self.texts("captions"), ["Table 1: Results.", "Fig. 2.", "Fig. 3."])
        self.assertEqual([c.metadata.figure_reading_order for c in self.doc.captions], [0, 1, 2])
        self.assertEqual([c.metadata.figure_type for c in self.doc.captions], ["table", "figure", "figure"])
        # caption boxes hug the caption, not the whole figure
        self.assertLess(self.doc.captions[0].boxes[0].h, 0.05)

    def test_figures_need_a_graphic_box(self):
        (figure,) = self.doc.figures
        self.assertEqual(figure.metadata.figure_reading_order, 1)
        self.assertEqual(figure.text, "axis")

    def test_footnotes_and_table_notes(self):
        self.assertEqual(self.texts("footnotes"), ["foot.", "note."])
        self.assertEqual([n.metadata.note_type for n in self.doc.footnotes], ["footnote", "table_note"])
        self.assertEqual(self.doc.footnotes[1].metadata.figure_reading_order, 0)

    def test_equations(self):
        self.assertEqual(self.texts("equations"), ["x=y (1)"])
        self.assertEqual(self.doc.equations[0].metadata.label, "(1)")

    def test_text_flow_layers_do_not_share_tokens(self):
        claimed = set()
        for layer in TEXT_FLOW_LAYERS:
            for entity in getattr(self.doc, layer):
                for token in entity.intersect_by_span("tokens"):
                    self.assertNotIn(token.spans[0].start, claimed, f"{layer}: {token.text}")
                    claimed.add(token.spans[0].start)

    def test_round_trip(self):
        doc = Document.from_json(self.doc.to_json())
        for layer in TEXT_FLOW_LAYERS + ("tables", "figures", "abstracts", "sentences"):
            self.assertEqual([e.text for e in getattr(doc, layer)], self.texts(layer), layer)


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
        self.assertEqual(doc.reading_order_sections[0].metadata.region, "abstract")
        self.assertGreater(len(doc.tables), 0)
        self.assertGreaterEqual(len(doc.captions), len(doc.tables))
        self.assertGreater(len(doc.bibliographies), 0)
