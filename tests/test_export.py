import io
import zipfile

from .test_app import approved, edit


def test_export_requires_approval(client, uploaded):
    base = f"/api/projects/{uploaded['id']}"
    assert client.post(base + '/exports', json={'expected_revision': 1}).status_code == 409


def test_export_contains_highlighted_pdf_and_manifest(client, uploaded):
    project = approved(client, uploaded)
    base = f"/api/projects/{project['id']}"

    result = client.post(base + '/exports',
                         json={'expected_revision': project['current_revision']})
    assert result.status_code == 200, result.text

    archive = zipfile.ZipFile(io.BytesIO(client.get(result.json()['url']).content))
    names = archive.namelist()
    assert 'highlighted-assignment.pdf' in names
    assert 'source-manifest.json' in names
    assert any(name.startswith('brief-') for name in names)


def test_editing_invalidates_the_old_export(client, uploaded):
    project = approved(client, uploaded)
    base = f"/api/projects/{project['id']}"
    url = client.post(base + '/exports',
                      json={'expected_revision': project['current_revision']}).json()['url']

    edit(client, project, project['revision'])
    assert client.get(url).status_code == 409
