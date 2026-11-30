import io
import sys

from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph


def iter_block_items(parent):
    parent_elm = parent.element.body
    for child in parent_elm.iterchildren():
        if child.tag == qn("w:p"):
            yield Paragraph(child, parent)
        elif child.tag == qn("w:tbl"):
            yield Table(child, parent)


def dump(path, out):
    doc = Document(path)
    out.write("=" * 100 + "\n")
    out.write("FILE: %s\n" % path)
    out.write("sections: %d paragraphs: %d tables: %d inline_shapes: %d\n" % (
        len(doc.sections), len(doc.paragraphs), len(doc.tables), len(doc.inline_shapes)))
    out.write("=" * 100 + "\n")
    for block in iter_block_items(doc):
        if isinstance(block, Paragraph):
            text = block.text.strip()
            if text:
                style = block.style.name if block.style is not None else "?"
                out.write("[%s] %s\n" % (style, text))
        else:
            out.write("--- TABLE ---\n")
            for row in block.rows:
                cells = []
                for c in row.cells:
                    cells.append(" / ".join(p.text.strip() for p in c.paragraphs if p.text.strip()))
                out.write(" | ".join(cells) + "\n")
            out.write("--- END TABLE ---\n")


if __name__ == "__main__":
    target = sys.argv[1]
    with io.open(target, "w", encoding="utf-8") as out:
        for p in sys.argv[2:]:
            dump(p, out)
    print("written", target)