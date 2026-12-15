"""
Map regions given as boxes (from a layout model, or drawn by hand) onto a document's tokens.

Every layout source should go through the same rule, so that regions from different sources
(Grobid, Docling, a human correction) cover tokens in the same way and can be compared token
by token.

The rule: a token belongs to a region if the center of one of its boxes lies inside one of the
region's boxes, on the same page. Plain box overlap picks up tokens from neighbouring lines,
because a layout model's line boxes and pdfplumber's token boxes rarely agree exactly.

@gsireesh
"""

from typing import Iterable, List, Set, Tuple

from papermage.magelib import Box, Document, Entity, Span, TokensFieldName
from papermage.utils.merge import cluster_and_merge_neighbor_spans


def box_contains_center(region: Box, token_box: Box) -> bool:
    """Whether ``token_box``'s center lies inside ``region`` (edges included), on the same page."""
    if region.page != token_box.page:
        return False
    x, y = token_box.center
    return region.l <= x <= region.l + region.w and region.t <= y <= region.t + region.h


def merge_spans(spans: Iterable[Span]) -> List[Span]:
    """Merge spans separated by at most one character (the space or newline between tokens)."""
    return list(cluster_and_merge_neighbor_spans(sorted(spans, key=lambda s: s.start)).merged)


def block_boxes(boxes: Iterable[Box], max_gap: float = 1.5, max_word_gap: float = 1.0) -> List[Box]:
    """Group line boxes into blocks and return one enclosing box per block.

    Two boxes on the same page belong to the same block when either

    * they overlap horizontally and the vertical gap between them is at most ``max_gap`` line
      heights (consecutive lines of a column), or
    * they share a line and the horizontal gap between them is at most ``max_word_gap`` line
      heights (two sentences side by side; a column gutter is wider).

    Blocks grow transitively. So a paragraph's lines become one box, while a paragraph that
    continues into the next column or onto the next page gets one box per part, rather than one
    box stretched across the gap and over whatever lies in it.

    Blocks come back in the order of their first box in ``boxes`` (e.g. reading order).
    """
    # (index of first box, enclosing box, line height); the line height is the smallest member's,
    # so a grown block doesn't widen its own joining tolerance
    Block = Tuple[int, Box, float]

    def joins(a: Block, b: Block) -> bool:
        box_a, box_b = a[1], b[1]
        if box_a.page != box_b.page:
            return False
        line_height = min(a[2], b[2])
        h_gap = max(box_a.l, box_b.l) - min(box_a.l + box_a.w, box_b.l + box_b.w)  # < 0: overlap
        v_gap = max(box_a.t, box_b.t) - min(box_a.t + box_a.h, box_b.t + box_b.h)
        if h_gap < 0:
            return v_gap <= max_gap * line_height
        same_line = v_gap < -0.5 * line_height
        return same_line and h_gap <= max_word_gap * line_height

    def merge(a: Block, b: Block) -> Block:
        return (min(a[0], b[0]), Box.create_enclosing_box([a[1], b[1]]), min(a[2], b[2]))

    blocks: List[Block] = []
    for index, box in enumerate(boxes):
        merged: Block = (index, box, box.h)
        changed = True
        while changed:  # a grown block may reach blocks it didn't before
            changed = False
            for block in list(blocks):
                if joins(block, merged):
                    merged = merge(block, merged)
                    blocks.remove(block)
                    changed = True
        blocks.append(merged)
    return [box for _, box, _ in sorted(blocks, key=lambda b: b[0])]


class BoxTokenMapper:
    """Assigns tokens to regions with ``box_contains_center``.

    With ``exclusive=True`` (the default) a token goes to the first region that claims it and is
    skipped by later ones, so regions mapped in reading order give a disjoint layer. Use one
    mapper per set of layers that should not share tokens.
    """

    def __init__(self, doc: Document, token_layer: str = TokensFieldName, exclusive: bool = True):
        if token_layer not in doc.layers:
            raise ValueError(f"Document has no {token_layer!r} layer")
        self.doc = doc
        self.token_layer = token_layer
        self.exclusive = exclusive
        self._claimed: Set[Tuple[int, int]] = set()

    def tokens(self, boxes: List[Box]) -> List[Entity]:
        """Tokens whose center lies in any of ``boxes``, in document order, claiming them if exclusive."""
        found = {}
        for box in boxes:
            for token in self.doc.intersect_by_box(query=Entity(boxes=[box]), name=self.token_layer):
                key = (token.spans[0].start, token.spans[-1].end)
                if key in found or (self.exclusive and key in self._claimed):
                    continue
                if any(box_contains_center(box, token_box) for token_box in token.boxes):
                    found[key] = token
        if self.exclusive:
            self._claimed.update(found)
        return [found[key] for key in sorted(found)]

    def spans(self, boxes: List[Box]) -> List[Span]:
        """Spans of ``tokens(boxes)``, with neighbouring tokens merged."""
        return merge_spans(Span(s.start, s.end) for token in self.tokens(boxes) for s in token.spans)
