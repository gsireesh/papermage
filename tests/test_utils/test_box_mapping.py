"""
@gsireesh
"""

import unittest

from papermage.magelib import Box, Document, Entity, Span
from papermage.utils.box_mapping import BoxTokenMapper, box_contains_center, merge_spans


def make_doc() -> Document:
    # "aa bb\ncc" laid out on two lines; a second page with "dd".
    symbols = "aa bb\ncc dd"
    tokens = [
        Entity(spans=[Span(0, 2)], boxes=[Box(0.1, 0.1, 0.1, 0.05, page=0)]),
        Entity(spans=[Span(3, 5)], boxes=[Box(0.3, 0.1, 0.1, 0.05, page=0)]),
        Entity(spans=[Span(6, 8)], boxes=[Box(0.1, 0.16, 0.1, 0.05, page=0)]),
        Entity(spans=[Span(9, 11)], boxes=[Box(0.1, 0.1, 0.1, 0.05, page=1)]),
    ]
    doc = Document(symbols=symbols)
    doc.annotate_layer(name="tokens", entities=tokens)
    return doc


class TestBoxContainsCenter(unittest.TestCase):
    def test_center_inside(self):
        self.assertTrue(box_contains_center(Box(0, 0, 1, 1, page=0), Box(0.4, 0.4, 0.2, 0.2, page=0)))

    def test_overlap_without_center(self):
        self.assertFalse(box_contains_center(Box(0, 0, 0.45, 1, page=0), Box(0.4, 0.4, 0.2, 0.2, page=0)))

    def test_center_on_edge_counts(self):
        self.assertTrue(box_contains_center(Box(0, 0, 0.5, 1, page=0), Box(0.4, 0.4, 0.2, 0.2, page=0)))

    def test_other_page(self):
        self.assertFalse(box_contains_center(Box(0, 0, 1, 1, page=1), Box(0.4, 0.4, 0.2, 0.2, page=0)))


class TestBoxTokenMapper(unittest.TestCase):
    def test_first_line_only(self):
        # Reaches into the second line's tokens, but not past their centers.
        line = [Box(0.05, 0.09, 0.4, 0.09, page=0)]
        mapper = BoxTokenMapper(make_doc())
        self.assertEqual([t.text for t in mapper.tokens(line)], ["aa", "bb"])

    def test_neighbouring_tokens_merge(self):
        boxes = [Box(0.05, 0.09, 0.4, 0.07, page=0), Box(0.05, 0.16, 0.2, 0.07, page=0)]
        self.assertEqual(BoxTokenMapper(make_doc()).spans(boxes), [Span(0, 8)])

    def test_exclusive_claims_once(self):
        mapper = BoxTokenMapper(make_doc())
        everything = [Box(0, 0, 1, 1, page=0)]
        self.assertEqual(len(mapper.tokens(everything)), 3)
        self.assertEqual(mapper.tokens(everything), [])

    def test_non_exclusive_reuses(self):
        mapper = BoxTokenMapper(make_doc(), exclusive=False)
        everything = [Box(0, 0, 1, 1, page=0)]
        self.assertEqual(len(mapper.tokens(everything)), 3)
        self.assertEqual(len(mapper.tokens(everything)), 3)

    def test_document_order_across_boxes(self):
        boxes = [Box(0, 0, 1, 1, page=1), Box(0, 0, 1, 1, page=0)]
        self.assertEqual([t.text for t in BoxTokenMapper(make_doc()).tokens(boxes)], ["aa", "bb", "cc", "dd"])

    def test_missing_layer(self):
        with self.assertRaises(ValueError):
            BoxTokenMapper(Document(symbols="x"))


class TestMergeSpans(unittest.TestCase):
    def test_merge_and_keep_gaps(self):
        self.assertEqual(
            merge_spans([Span(6, 8), Span(0, 2), Span(3, 5), Span(20, 22)]), [Span(0, 8), Span(20, 22)]
        )
