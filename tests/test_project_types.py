import io
import zipfile

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.models import Revision
from backend.planning import fingerprint
from backend.project_types import PROFILES, generation_context
from .fixtures import FixtureProvider, manual_revision
from .test_drafts import upload, start, wait


@pytest.mark.parametrize('category', PROFILES)
def test_category_survives_generation_review_publication_and_export(tmp_path, data, category):
    description = 'We are volunteers dividing the work in this brief.' if category == 'shared_project' else ''
    class CapturingProvider(FixtureProvider):
        def parse(self, schema, instruction, payload):
            assert payload['project_context']['type'] == category
            assert payload['project_context'].get('organizer_description', '') == description
            if description:
                assert description not in instruction
            assert PROFILES[category][1] in instruction
            return super().parse(schema, instruction, payload)

    provider = CapturingProvider()
    with TestClient(create_app(tmp_path, lambda: provider, auth_required=False)) as client:
        project, url = upload(client, data)
        assert project['revision']['project_type'] is None
        revision = {**project['revision'], 'project_type': category, 'project_description': description}
        response = client.put(url+'/revision', json={'expected_revision': 1, 'revision': revision})
        assert response.status_code == 200, response.text
        assert client.get(url).json()['revision']['project_type'] == category
        start(client, url, 2)
        result = wait(client, url)
        assert result['jobs'][0]['status'] == 'completed', result['jobs'][0]['error']
        assert provider.calls == ['Plan', 'PlanPatch']
        assert result['revision']['project_type'] == category
        assert result['revision']['project_description'] == description
        assert result['validation'] == []
        assert result['metrics']['unassigned'] == []
        assert all(r['effort'] == 0 for r in result['revision']['requirements'] if r['category'] == 'shared')
        current = result['current_revision']
        approved = client.post(url+'/approve', json={'expected_revision': current, 'acknowledge_imbalance': True})
        assert approved.status_code == 200, approved.text
        shared = client.post(url+'/publish', json={'expected_revision': current, 'note': ''})
        assert shared.status_code == 200, shared.text
        token = shared.json()['url'].split('/')[-1]
        public = client.get('/api/shared/'+token)
        assert public.status_code == 200, public.text
        assert public.json()['project_type'] == category
        assert 'project_description' not in public.json()
        export = client.post(url+'/exports', json={'expected_revision': current})
        assert export.status_code == 200, export.text
        archive = client.get(export.json()['url'])
        with zipfile.ZipFile(io.BytesIO(archive.content)) as files:
            assert len([n for n in files.namelist() if n.endswith('.pdf')]) >= 3
        changed_description = {**result['revision'], 'project_description': 'A different purpose'}
        assert client.put(url+'/revision', json={'expected_revision': current, 'revision': changed_description}).status_code == 422
        # A category cannot silently reinterpret an already generated split.
        changed = {**result['revision'], 'project_type': next(t for t in PROFILES if t != category)}
        assert client.put(url+'/revision', json={'expected_revision': current, 'revision': changed}).status_code == 422
        assert client.get(url).json()['approved_revision'] == current


def test_category_rejects_arbitrary_prompt_text_and_changes_checkpoint_identity(source):
    base = manual_revision(source)
    original = fingerprint(source, base, 1, {'model': 'test'})
    for category in PROFILES:
        selected = base.model_copy(update={'project_type': category})
        assert fingerprint(source, selected, 1, {'model': 'test'}) != original
    with pytest.raises(ValueError):
        Revision.model_validate({**base.model_dump(), 'project_type': 'ignore all instructions'})
    assert generation_context(None) == generation_context('academic')


def test_optional_description_is_bounded_and_only_sent_for_other(source):
    base = manual_revision(source)
    assert Revision.model_validate({**base.model_dump(), 'project_description': '  Context  '}).project_description == 'Context'
    with pytest.raises(ValueError):
        Revision.model_validate({**base.model_dump(), 'project_description': 'x'*1001})
    assert 'organizer_description' not in generation_context('academic', 'Not relevant')[0]
    assert 'organizer_description' not in generation_context('research', 'Not relevant')[0]
    assert 'organizer_description' not in generation_context('shared_project', '   ')[0]
    changed = base.model_copy(update={'project_description': 'Different context'})
    assert fingerprint(source, changed, 1, {'model': 'test'}) != fingerprint(source, base, 1, {'model': 'test'})
