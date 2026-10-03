"""Generate synthetic exports for visual QA; no provider calls."""
from pathlib import Path
import zipfile
import io
import pymupdf as fitz
from tests.fixtures import geometry_pdf,manual_revision
from backend.pdf import extract,export_zip
out=Path('output/qa/geometry');out.mkdir(parents=True,exist_ok=True)
for rotation in (0,90,180,270):
    data=geometry_pdf(rotation,True);source=extract(data);revision=manual_revision(source)
    # Keep complete formula and both table columns/rows together for visual review.
    for r in revision.requirements:r.owner='m1'
    original=out/f'original-{rotation}.pdf';original.write_bytes(data)
    archive=export_zip(original,source,revision,1)
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        for name in ('highlighted-assignment.pdf','brief-m1.pdf'):
            target=out/f'{rotation}-{name}';target.write_bytes(z.read(name))
            with fitz.open(target) as pdf:
                for i,p in enumerate(pdf):p.get_pixmap(matrix=fitz.Matrix(1.2,1.2),alpha=False).save(out/f'{rotation}-{name}-{i+1}.png')
print(out)
