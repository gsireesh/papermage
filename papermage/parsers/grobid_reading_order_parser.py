"""
Reading-order layers from Grobid's full-text TEI.

Ported from ht-max's ``papermage_components/reading_order_parser.py``, with these changes:

* Sections are keyed by their position in the TEI, not their title, so duplicate or missing
  headings no longer overwrite one another.
* Section headings are their own layer (``sections``) instead of the first paragraph of the
  section.
* Paragraphs are built from Grobid's sentence boxes mapped straight onto tokens, instead of
  per-column enclosing boxes intersected with tokens. This also yields a ``sentences`` layer.

@gsireesh
"""

import os
import xml.etree.ElementTree as ET
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from grobid_client.grobid_client import GrobidClient

from papermage.magelib import (
    Box,
    Document,
    Entity,
    Metadata,
    PagesFieldName,
    Span,
    TokensFieldName,
)
from papermage.parsers.parser import Parser
from papermage.utils.merge import cluster_and_merge_neighbor_spans

NS = {"tei": "http://www.tei-c.org/ns/1.0"}

ParagraphsFieldName = "reading_order_sections"
SectionsFieldName = "sections"
SentencesFieldName = "sentences"

PageSizes = Dict[int, Tuple[float, float]]


def get_page_sizes(root: ET.Element) -> PageSizes:
    """Page width and height in PDF points, keyed by 0-based page number."""
    facsimile = root.find(".//tei:facsimile", NS)
    if facsimile is None:
        raise ValueError("No <facsimile> in Grobid XML; was it requested with tei_coordinates?")
    return {
        int(surface.attrib["n"]) - 1: (float(surface.attrib["lrx"]), float(surface.attrib["lry"]))
        for surface in facsimile.findall("tei:surface", NS)
    }


def parse_coords(coords: str, page_sizes: PageSizes) -> List[Box]:
    """Grobid ``coords`` ("page,x,y,w,h;...", 1-based pages, points) to relative boxes."""
    boxes = []
    for box_coords in coords.split(";"):
        if not box_coords:
            continue
        page, x, y, w, h = box_coords.split(",")
        page_number = int(page) - 1
        boxes.append(
            Box(l=float(x), t=float(y), w=float(w), h=float(h), page=page_number).to_relative(
                *page_sizes[page_number]
            )
        )
    return boxes


def _box_contains_point(box: Box, x: float, y: float) -> bool:
    return box.l <= x <= box.l + box.w and box.t <= y <= box.t + box.h


class _TokenMapper:
    """Maps Grobid boxes onto the document's tokens.

    A token belongs to a set of boxes if its center falls inside one of them. Plain box overlap
    picks up tokens from neighbouring lines, since Grobid's line boxes and pdfplumber's token
    boxes don't agree exactly. Each token is assigned at most once, in the order elements are
    mapped, so the resulting layers are disjoint.
    """

    def __init__(self, doc: Document):
        self.doc = doc
        self.claimed: Set[Tuple[int, int]] = set()

    def spans_for(self, boxes: List[Box]) -> List[Span]:
        token_spans = []
        for box in boxes:
            for token in self.doc.intersect_by_box(query=Entity(boxes=[box]), name=TokensFieldName):
                if not any(_box_contains_point(box, *tb.center) for tb in token.boxes if tb.page == box.page):
                    continue
                for span in token.spans:
                    key = (span.start, span.end)
                    if key not in self.claimed:
                        self.claimed.add(key)
                        token_spans.append(Span(start=span.start, end=span.end))
        return merge_spans(token_spans)


def merge_spans(spans: Iterable[Span]) -> List[Span]:
    """Merge spans separated by at most one character (the space or newline between tokens)."""
    return list(cluster_and_merge_neighbor_spans(sorted(spans, key=lambda s: s.start)).merged)


def _element_text(element: ET.Element) -> str:
    return " ".join("".join(element.itertext()).split())


class GrobidReadingOrderParser(Parser):
    """Adds reading-order layers to a document that already has pdfplumber tokens.

    Layers:
        ``reading_order_sections``: body paragraphs in reading order. Metadata ``section_name``
            (``None`` for untitled sections), ``section_reading_order`` and
            ``paragraph_reading_order``.
        ``sections``: section headings. Metadata ``section_name``, ``section_number`` (Grobid's
            ``n`` attribute, if any) and ``section_reading_order``.
        ``sentences``: Grobid's sentences within those paragraphs, with the paragraph's metadata
            plus ``sentence_reading_order``.

    Run a Grobid server, e.g.:
    > docker run --rm -p 8070:8070 grobid/grobid:0.8.2-crf
    """

    def __init__(
        self,
        grobid_server_url: str = "http://localhost:8070",
        check_server: bool = True,
        timeout: int = 600,
        **grobid_client_kwargs: Any,
    ):
        self.client = GrobidClient(
            grobid_server=grobid_server_url,
            coordinates=["head", "s"],
            timeout=timeout,
            check_server=check_server,
            **grobid_client_kwargs,
        )

    def parse(  # type: ignore[override]
        self, input_pdf_path: str, doc: Document, xml_out_dir: Optional[str] = None
    ) -> Document:
        _, status, xml = self.client.process_pdf(
            service="processFulltextDocument",
            pdf_file=input_pdf_path,
            generate_ids=False,
            consolidate_header=False,
            consolidate_citations=False,
            include_raw_citations=False,
            include_raw_affiliations=False,
            tei_coordinates=True,
            segment_sentences=True,
        )
        if status != 200 or xml is None:
            raise RuntimeError(f"Grobid failed on {input_pdf_path} (status {status}): {xml}")

        if xml_out_dir:
            os.makedirs(xml_out_dir, exist_ok=True)
            stem = os.path.splitext(os.path.basename(input_pdf_path))[0]
            with open(os.path.join(xml_out_dir, f"{stem}.xml"), "w") as f_out:
                f_out.write(xml)

        return self.parse_xml(xml, doc)

    @staticmethod
    def parse_xml(xml: str, doc: Document) -> Document:
        """Annotate ``doc`` from Grobid TEI. Separate from ``parse`` so it runs without a server."""
        for field in (PagesFieldName, TokensFieldName):
            if field not in doc.layers:
                raise ValueError(f"Document is missing the {field!r} layer; parse it with PDFPlumberParser first")

        root = ET.fromstring(xml)
        page_sizes = get_page_sizes(root)
        mapper = _TokenMapper(doc)

        headings: List[Entity] = []
        paragraphs: List[Entity] = []
        sentences: List[Entity] = []

        divs = root.findall("./tei:text/tei:body/tei:div", NS)
        for section_order, div in enumerate(divs):
            head = div.find("tei:head", NS)
            section_name = _element_text(head) if head is not None else None
            if section_name == "":
                section_name = None

            if head is not None and head.attrib.get("coords"):
                boxes = parse_coords(head.attrib["coords"], page_sizes)
                spans = mapper.spans_for(boxes)
                if spans:
                    headings.append(
                        Entity(
                            spans=spans,
                            boxes=boxes,
                            metadata=Metadata(
                                section_name=section_name,
                                section_number=head.attrib.get("n"),
                                section_reading_order=section_order,
                            ),
                        )
                    )

            paragraph_order = 0
            for p in div.findall("tei:p", NS):
                paragraph_metadata = dict(
                    section_name=section_name,
                    section_reading_order=section_order,
                    paragraph_reading_order=paragraph_order,
                )
                paragraph_sentences = []
                for s in p.findall("tei:s", NS):
                    if not s.attrib.get("coords"):
                        continue
                    boxes = parse_coords(s.attrib["coords"], page_sizes)
                    spans = mapper.spans_for(boxes)
                    if not spans:
                        continue
                    paragraph_sentences.append(
                        Entity(
                            spans=spans,
                            boxes=boxes,
                            metadata=Metadata(
                                **paragraph_metadata, sentence_reading_order=len(paragraph_sentences)
                            ),
                        )
                    )
                if not paragraph_sentences:
                    continue

                paragraphs.append(
                    Entity(
                        spans=merge_spans(span for s in paragraph_sentences for span in s.spans),
                        boxes=[box for s in paragraph_sentences for box in s.boxes],
                        metadata=Metadata(**paragraph_metadata),
                    )
                )
                sentences.extend(paragraph_sentences)
                paragraph_order += 1

        doc.annotate_layer(name=ParagraphsFieldName, entities=paragraphs)
        doc.annotate_layer(name=SectionsFieldName, entities=headings)
        doc.annotate_layer(name=SentencesFieldName, entities=sentences)
        return doc
