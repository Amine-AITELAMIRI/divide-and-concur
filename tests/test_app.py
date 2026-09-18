from backend.models import Source

from .fixtures import manual_revision


def edit(client, project, revision):
    return client.put(
        f"/api/projects/{project['id']}/revision",
        json={'expected_revision': project['current_revision'], 'revision': revision})


def approved(client, project):
    revision = manual_revision(Source.model_validate(project['source'])).model_dump()
    project = edit(client, project, revision).json()
    result = client.post(
        f"/api/projects/{project['id']}/approve",
        json={'expected_revision': project['current_revision']})
    assert result.status_code == 200, result.text
    return result.json()


def test_upload_and_read_back(client, uploaded, data):
    project = uploaded
    base = f"/api/projects/{project['id']}"

    assert client.get(base + '/source.pdf').content == data
    assert client.get(base + '/pages/1.png').content.startswith(b'\x89PNG')
    assert client.get(base + '/pages/0.png').status_code == 404

    # Upload placeholders are not a proposal yet.
    assert client.post(base + '/approve',
                       json={'expected_revision': 1}).status_code == 422


def test_edit_creates_a_revision_and_clears_approval(client, uploaded):
    project = approved(client, uploaded)
    assert project['approved_revision'] == project['current_revision']

    project = edit(client, project, project['revision']).json()
    assert project['approved_revision'] is None
    assert project['current_revision'] == 3


def test_stale_edit_is_rejected(client, uploaded):
    project = uploaded
    first = edit(client, project, project['revision'])
    assert first.status_code == 200

    # Same expected_revision twice: the second is stale.
    second = edit(client, project, project['revision'])
    assert second.status_code == 409


def test_validation_reports_missing_coverage(client, uploaded):
    project = uploaded
    revision = project['revision']
    # Drop the last requirement: its text is now unclassified.
    revision['requirements'] = revision['requirements'][:-1]

    result = edit(client, project, revision)
    assert result.status_code == 422
    assert any('Unclassified source text' in e for e in result.json()['detail'])


def test_split_at_word_boundary(client, uploaded):
    project = uploaded
    base = f"/api/projects/{project['id']}"
    requirement = project['revision']['requirements'][0]
    ref = requirement['refs'][0]
    passage = next(x for x in project['source']['passages'] if x['id'] == ref['passage_id'])
    offset = passage['words'][1]['start']

    result = client.post(base + '/split', json={
        'expected_revision': 1,
        'requirement_id': requirement['id'],
        'ref_index': 0,
        'offset': offset,
        'confirm_independent': True,
    })
    assert result.status_code == 200, result.text

    project = result.json()
    a, b = project['revision']['requirements'][:2]
    assert a['refs'][0]['end'] == b['refs'][0]['start'] == offset
    assert a['needs_review'] and b['needs_review']


def test_split_refuses_partial_word(client, uploaded):
    project = uploaded
    base = f"/api/projects/{project['id']}"
    requirement = project['revision']['requirements'][0]
    ref = requirement['refs'][0]
    passage = next(x for x in project['source']['passages'] if x['id'] == ref['passage_id'])

    result = client.post(base + '/split', json={
        'expected_revision': 1,
        'requirement_id': requirement['id'],
        'ref_index': 0,
        'offset': passage['words'][0]['start'] + 1,
        'confirm_independent': True,
    })
    assert result.status_code == 422


def test_member_shares_must_total_100(client, uploaded):
    project = uploaded
    revision = project['revision']
    revision['members'][0]['target'] = 75

    result = edit(client, project, revision)
    assert result.status_code == 422
    assert 'total 100%' in result.text


def test_metrics_follow_the_owners(client, uploaded):
    project = approved(client, uploaded)
    workloads = project['metrics']['workloads']
    assert [w['member_id'] for w in workloads] == ['m1', 'm2']
    for workload in workloads:
        assert workload['target'] == 50
