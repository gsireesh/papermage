"""
Reading-order and layout layers from Grobid's full-text TEI.

Ported from ht-max's ``papermage_components/reading_order_parser.py``, with these changes:

* Sections are keyed by their position in the TEI, not their title, so duplicate or missing
  headings no longer overwrite one another.
* Section headings are their own layer (``sections``) instead of the first paragraph of the
  section.
* Paragraphs are built from Grobid's sentence boxes mapped straight onto tokens (see
  ``papermage.utils.box_mapping``), instead of per-column enclosing boxes intersected with
  tokens. This also yields a ``sentences`` layer.
* Reading order covers the abstract and back matter (acknowledgements, appendices, ...), not
  just the body.
* Layout layers (tables, figures, captions, footnotes, equations, title, authors, ...) come from
  Grobid too, so no layout model has to run locally.

@gsireesh
"""

import os
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Tuple

from grobid_client.grobid_client import GrobidClient

from papermage.magelib import (
    AbstractsFieldName,
    AuthorsFieldName,
    BibliographiesFieldName,
    Box,
    CaptionsFieldName,
    Document,
    Entity,
    EquationsFieldName,
    FiguresFieldName,
    FootnotesFieldName,
    Metadata,
    PagesFieldName,
    TablesFieldName,
    TitlesFieldName,
    TokensFieldName,
)
from papermage.parsers.parser import Parser
from papermage.utils.box_mapping import BoxTokenMapper, block_boxes, box_contains_center, merge_spans

NS = {"tei": "http://www.tei-c.org/ns/1.0"}
XML_ID = "{http://www.w3.org/XML/1998/namespace}id"

ParagraphsFieldName = "reading_order_sections"
SectionsFieldName = "sections"
SentencesFieldName = "sentences"
AffiliationsFieldName = "affiliations"

# TEI elements Grobid should return coordinates for. `figure` also brings the coordinates of its
# `table` / `graphic` children.
GROBID_COORDINATES = ["head", "s", "figure", "note", "formula", "biblStruct", "title", "persName", "affiliation"]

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


def _element_text(element: Optional[ET.Element]) -> Optional[str]:
    if element is None:
        return None
    return " ".join("".join(element.itertext()).split()) or None


class _TeiAnnotator:
    """Builds every layer from one TEI document.

    Text-flow layers (headings, sentences, captions, notes, equations, header fields,
    bibliography entries) share one exclusive token mapper, so no token lands in two of them.
    Reading order claims first. Table and figure regions use a second mapper: they overlap no
    text-flow layer in practice, and they shouldn't lose tokens to one if Grobid misplaces it.
    """

    def __init__(self, root: ET.Element, doc: Document):
        self.root = root
        self.doc = doc
        self.page_sizes = get_page_sizes(root)
        self.text = BoxTokenMapper(doc)
        self.regions = BoxTokenMapper(doc)

    def boxes(self, element: Optional[ET.Element]) -> List[Box]:
        if element is None or not element.attrib.get("coords"):
            return []
        return parse_coords(element.attrib["coords"], self.page_sizes)

    def text_entity(self, element: Optional[ET.Element], **metadata: Any) -> Optional[Entity]:
        """An entity for ``element``'s boxes and the tokens in them, or None if there are none."""
        boxes = self.boxes(element)
        spans = self.text.spans(boxes) if boxes else []
        if not spans:
            return None
        return Entity(spans=spans, boxes=boxes, metadata=Metadata(**metadata))

    # --- reading order -------------------------------------------------------------------

    def reading_order(self) -> Tuple[List[Entity], List[Entity], List[Entity], List[Entity]]:
        """Paragraphs, headings and sentences of the abstract, body and back matter, plus the
        ``abstracts`` entities."""
        sections: List[Tuple[str, Optional[str], ET.Element]] = []  # (region, default name, div)
        for div in self.root.findall("./tei:teiHeader/tei:profileDesc/tei:abstract/tei:div", NS):
            sections.append(("abstract", "Abstract", div))
        for div in self.root.findall("./tei:text/tei:body/tei:div", NS):
            sections.append(("body", None, div))
        for outer in self.root.findall("./tei:text/tei:back/tei:div", NS):
            region = outer.attrib.get("type") or "back"
            if region == "references":
                continue
            inner = outer.findall("tei:div", NS)
            for div in inner or [outer]:
                sections.append((region, None, div))

        headings: List[Entity] = []
        paragraphs: List[Entity] = []
        sentences: List[Entity] = []
        abstracts: List[Entity] = []
        for section_order, (region, default_name, div) in enumerate(sections):
            head = div.find("tei:head", NS)
            section_name = _element_text(head) or default_name
            heading = self.text_entity(
                head,
                section_name=section_name,
                section_number=head.attrib.get("n") if head is not None else None,
                section_reading_order=section_order,
                region=region,
            )
            if heading is not None:
                headings.append(heading)

            section_paragraphs = []
            for p in div.findall("tei:p", NS):
                paragraph_metadata = dict(
                    section_name=section_name,
                    section_reading_order=section_order,
                    paragraph_reading_order=len(section_paragraphs),
                    region=region,
                )
                paragraph_sentences = []
                for s in p.findall("tei:s", NS):
                    sentence = self.text_entity(
                        s, **paragraph_metadata, sentence_reading_order=len(paragraph_sentences)
                    )
                    if sentence is not None:
                        paragraph_sentences.append(sentence)
                if not paragraph_sentences:
                    continue
                section_paragraphs.append(
                    Entity(
                        spans=merge_spans(span for s in paragraph_sentences for span in s.spans),
                        # one box per column/page block, not Grobid's per-line sentence boxes
                        boxes=block_boxes(box for s in paragraph_sentences for box in s.boxes),
                        metadata=Metadata(**paragraph_metadata),
                    )
                )
                sentences.extend(paragraph_sentences)

            paragraphs.extend(section_paragraphs)
            if region == "abstract" and section_paragraphs:
                abstracts.append(
                    Entity(
                        spans=merge_spans(span for p in section_paragraphs for span in p.spans),
                        boxes=block_boxes(box for p in section_paragraphs for box in p.boxes),
                        metadata=Metadata(section_reading_order=section_order),
                    )
                )
        return paragraphs, headings, sentences, abstracts

    # --- figures and tables --------------------------------------------------------------

    def figures_and_tables(self) -> Tuple[List[Entity], List[Entity], List[Entity], List[Entity]]:
        """Tables, figures, captions and table notes, linked by ``figure_reading_order``.

        A table's region is its ``<table>`` box, a figure's its ``<graphic>`` box; a figure
        without one (Grobid sometimes only finds the caption) gets no ``figures`` entity. The
        caption is the tokens in the ``<figure>`` boxes outside the region and the notes.
        """
        tables: List[Entity] = []
        figures: List[Entity] = []
        captions: List[Entity] = []
        notes: List[Entity] = []
        for figure_order, figure in enumerate(self.root.findall("./tei:text//tei:figure", NS)):
            is_table = figure.attrib.get("type") == "table"
            metadata = dict(
                figure_reading_order=figure_order,
                figure_type="table" if is_table else "figure",
                label=_element_text(figure.find("tei:label", NS)),
            )
            region_boxes = self.boxes(figure.find("tei:table" if is_table else "tei:graphic", NS))
            if region_boxes:
                region = Entity(
                    spans=self.regions.spans(region_boxes) or None,
                    boxes=region_boxes,
                    metadata=Metadata(**metadata, caption=_element_text(figure.find("tei:figDesc", NS))),
                )
                (tables if is_table else figures).append(region)

            note_boxes = []
            for note in figure.findall("tei:note", NS):
                note_boxes.extend(self.boxes(note))
                entity = self.text_entity(note, **metadata, note_type="table_note" if is_table else "figure_note")
                if entity is not None:
                    notes.append(entity)

            excluded = region_boxes + note_boxes
            caption_tokens = (
                [
                    token
                    for token in self.text.tokens(self.boxes(figure))
                    if not any(
                        box_contains_center(region, token_box) for region in excluded for token_box in token.boxes
                    )
                ]
                if excluded
                else self.text.tokens(self.boxes(figure))
            )
            if caption_tokens:
                captions.append(
                    Entity(
                        spans=merge_spans(span for t in caption_tokens for span in t.spans),
                        boxes=block_boxes(box for t in caption_tokens for box in t.boxes),
                        metadata=Metadata(**metadata),
                    )
                )
        return tables, figures, captions, notes

    # --- everything else -----------------------------------------------------------------

    def footnotes(self) -> List[Entity]:
        entities = []
        for note in self.root.findall("./tei:text//tei:note", NS):
            if note.attrib.get("place") != "foot":
                continue
            entity = self.text_entity(note, note_type="footnote", n=note.attrib.get("n"))
            if entity is not None:
                entities.append(entity)
        return entities

    def equations(self) -> List[Entity]:
        entities = []
        for formula in self.root.findall("./tei:text//tei:formula", NS):
            entity = self.text_entity(formula, label=_element_text(formula.find("tei:label", NS)))
            if entity is not None:
                entities.append(entity)
        return entities

    def header(self) -> Tuple[List[Entity], List[Entity], List[Entity]]:
        file_desc = self.root.find("./tei:teiHeader/tei:fileDesc", NS)
        if file_desc is None:
            return [], [], []
        titles = [e for e in [self.text_entity(file_desc.find("tei:titleStmt/tei:title", NS))] if e is not None]
        authors, affiliations = [], []
        seen_affiliations = set()
        for author in file_desc.findall("tei:sourceDesc/tei:biblStruct/tei:analytic/tei:author", NS):
            entity = self.text_entity(
                author.find("tei:persName", NS), name=_element_text(author.find("tei:persName", NS))
            )
            if entity is not None:
                authors.append(entity)
            for affiliation in author.findall("tei:affiliation", NS):
                key = affiliation.attrib.get("key") or affiliation.attrib.get("coords")
                if key in seen_affiliations:
                    continue  # Grobid repeats an affiliation under each of its authors
                seen_affiliations.add(key)
                entity = self.text_entity(affiliation, key=affiliation.attrib.get("key"))
                if entity is not None:
                    affiliations.append(entity)
        return titles, authors, affiliations

    def bibliography(self) -> List[Entity]:
        entities = []
        for bibl in self.root.findall("./tei:text/tei:back//tei:listBibl/tei:biblStruct", NS):
            title = bibl.find("tei:analytic/tei:title", NS)
            if title is None:
                title = bibl.find("tei:monogr/tei:title", NS)
            entity = self.text_entity(bibl, bib_id=bibl.attrib.get(XML_ID), title=_element_text(title))
            if entity is not None:
                entities.append(entity)
        return entities

    def annotate(self) -> Document:
        # order matters: earlier layers claim contested tokens
        paragraphs, headings, sentences, abstracts = self.reading_order()
        tables, figures, captions, figure_notes = self.figures_and_tables()
        footnotes = self.footnotes() + figure_notes
        equations = self.equations()
        titles, authors, affiliations = self.header()
        bibliography = self.bibliography()

        layers = {
            ParagraphsFieldName: paragraphs,
            SectionsFieldName: headings,
            SentencesFieldName: sentences,
            AbstractsFieldName: abstracts,
            TitlesFieldName: titles,
            AuthorsFieldName: authors,
            AffiliationsFieldName: affiliations,
            TablesFieldName: tables,
            FiguresFieldName: figures,
            CaptionsFieldName: captions,
            FootnotesFieldName: footnotes,
            EquationsFieldName: equations,
            BibliographiesFieldName: bibliography,
        }
        for name, entities in layers.items():
            self.doc.annotate_layer(name=name, entities=entities)
        return self.doc


class GrobidReadingOrderParser(Parser):
    """Adds reading-order and layout layers to a document that already has pdfplumber tokens.

    Reading order runs abstract, body, then back matter (acknowledgements, appendices, ...;
    not the references).

    Layers:
        ``reading_order_sections``: paragraphs in reading order. Metadata ``section_name``
            (``None`` for untitled sections; "Abstract" for the abstract),
            ``section_reading_order``, ``paragraph_reading_order`` and ``region`` ("abstract",
            "body", or the back-matter div's type, e.g. "acknowledgement", "annex").
        ``sections``: section headings. Metadata ``section_name``, ``section_number`` (Grobid's
            ``n`` attribute, if any), ``section_reading_order`` and ``region``.
        ``sentences``: Grobid's sentences within those paragraphs, with the paragraph's metadata
            plus ``sentence_reading_order``.
        ``abstracts``: one entity per abstract section.
        ``titles``, ``authors``, ``affiliations``: from the header.
        ``tables``, ``figures``: the table body / graphic region. Metadata
            ``figure_reading_order``, ``figure_type``, ``label`` and ``caption``.
        ``captions``: caption text, with the same ``figure_reading_order`` as its table/figure.
        ``footnotes``: page footnotes (``note_type`` "footnote") and table/figure notes
            (``note_type`` "table_note" / "figure_note", with ``figure_reading_order``).
        ``equations``: display formulas. ``bibliographies``: reference-list entries.

    Run a Grobid server, e.g.:
    > docker run --rm -p 8070:8070 grobid/grobid:0.9.1-crf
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
            coordinates=GROBID_COORDINATES,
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

        return _TeiAnnotator(ET.fromstring(xml), doc).annotate()
