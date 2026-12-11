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
