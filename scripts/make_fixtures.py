from pathlib import Path
from tests.fixtures import assignment_pdf, geometry_pdf
out=Path(__file__).resolve().parent.parent/'output'/'fixtures'
out.mkdir(parents=True,exist_ok=True)
(out/'research-assignment.pdf').write_bytes(assignment_pdf())
for rotation in (0,90,180,270):
    (out/f'geometry-{rotation}.pdf').write_bytes(geometry_pdf(rotation,True))
print(out)
# Native, scanned and image variants exercise identical source instructions.
import pymupdf as fitz
from tests.fixtures import self_contained_assignment_pdf
with fitz.open(stream=assignment_pdf(),filetype='pdf') as original:
    (out/'research-assignment.png').write_bytes(original[0].get_pixmap(matrix=fitz.Matrix(2,2)).tobytes('png'))
with fitz.open(stream=self_contained_assignment_pdf(),filetype='pdf') as original,fitz.open() as scanned:
    for page in original:
        target=scanned.new_page(width=page.rect.width,height=page.rect.height)
        target.insert_image(target.rect,stream=page.get_pixmap(matrix=fitz.Matrix(2,2)).tobytes('png'))
    (out/'statistics-scan.pdf').write_bytes(scanned.tobytes())
