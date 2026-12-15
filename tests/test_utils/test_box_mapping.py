"""
@gsireesh
"""

import unittest

from papermage.magelib import Box, Document, Entity, Span
from papermage.utils.box_mapping import BoxTokenMapper, block_boxes, box_contains_center, merge_spans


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


class TestBlockBoxes(unittest.TestCase):
    # relative units; lines 0.012 tall with 0.004 leading, columns at 0.08-0.48 and 0.52-0.92
    @staticmethod
    def line(top: float, left: float = 0.08, w: float = 0.40, page: int = 0) -> Box:
        return Box(left, top, w, 0.012, page=page)

    def test_lines_of_a_column_become_one_box(self):
        boxes = [self.line(0.50), self.line(0.516, w=0.38), self.line(0.532, w=0.20)]
        (block,) = block_boxes(boxes)
        self.assertAlmostEqual(block.t, 0.50)
        self.assertAlmostEqual(block.t + block.h, 0.544)
        self.assertAlmostEqual(block.w, 0.40)

    def test_sentences_side_by_side_on_a_line_join(self):
        boxes = [Box(0.08, 0.5, 0.15, 0.012, page=0), Box(0.236, 0.5, 0.244, 0.012, page=0)]
        self.assertEqual(len(block_boxes(boxes)), 1)

    def test_column_continuation_gives_two_boxes_in_order(self):
        boxes = [self.line(0.90), self.line(0.916), self.line(0.08, left=0.52), self.line(0.096, left=0.52)]
        left, right = block_boxes(boxes)
        self.assertAlmostEqual(left.l, 0.08)
        self.assertAlmostEqual(right.l, 0.52)

    def test_same_line_across_the_gutter_stays_apart(self):
        boxes = [self.line(0.5), self.line(0.5, left=0.52)]
        self.assertEqual(len(block_boxes(boxes)), 2)

    def test_page_break_gives_two_boxes(self):
        boxes = [self.line(0.95), self.line(0.05, page=1)]
        self.assertEqual([b.page for b in block_boxes(boxes)], [0, 1])

    def test_large_vertical_gap_splits(self):
        # a figure between two parts of a paragraph in one column
        boxes = [self.line(0.30), self.line(0.70)]
        self.assertEqual(len(block_boxes(boxes)), 2)

    def test_box_bridging_two_blocks_merges_them(self):
        boxes = [self.line(0.50), self.line(0.532), self.line(0.516)]
        self.assertEqual(len(block_boxes(boxes)), 1)

    def test_grown_blocks_do_not_bridge_the_gutter(self):
        # two full columns of lines side by side: tall blocks must not join across the gutter
        left = [self.line(0.80 + 0.016 * i) for i in range(6)]
        right = [self.line(0.80 + 0.016 * i, left=0.50) for i in range(6)]
        self.assertEqual(len(block_boxes(left + right)), 2)
