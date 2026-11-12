"""A frozen, verified fictional example; every visitor gets a private copy."""
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from .models import Revision
from .pdf import extract
from .validation import validate

ROOT = Path(__file__).resolve().parent.parent
PDF_SHA256 = '561c05d631808b081bc993e73ffa6278b34bc0b87c5e2201cbc80d337b43a936'


@lru_cache(maxsize=1)
def _template():
    # Production includes the built frontend; local development has public/.
    paths = [ROOT / 'frontend' / folder / 'samples/midnight-shuttle.pdf'
             for folder in ('public', 'dist')]
    pdf = next(path for path in paths if path.exists()).read_bytes()
    if sha256(pdf).hexdigest() != PDF_SHA256:
        raise ValueError('The sample PDF changed; its saved split must be verified again.')
    source = extract(pdf)
    revision = Revision.model_validate_json(
        (ROOT / 'backend/samples/midnight-shuttle.json').read_text())
    errors = validate(revision, source, final=True)
    if errors:
        raise ValueError('The saved sample split is invalid: ' + '; '.join(errors))
    return pdf, source, revision


def sample_project():
    pdf, source, revision = _template()
    return pdf, source.model_copy(deep=True), revision.model_copy(deep=True)
