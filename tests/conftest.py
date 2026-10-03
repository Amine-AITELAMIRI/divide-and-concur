import pytest
from fastapi.testclient import TestClient
from backend.app import create_app as secured_create_app
from functools import partial
create_app = partial(secured_create_app, auth_required=False)
from backend.pdf import extract
from .fixtures import assignment_pdf, FixtureProvider

@pytest.fixture
def data():
    return assignment_pdf()

@pytest.fixture
def source(data):
    return extract(data)

@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path,provider_factory=FixtureProvider)) as client:
        yield client

@pytest.fixture
def uploaded(client,data):
    r=client.post('/api/projects',files={'file':('assignment.pdf',data,'application/pdf')},data={'name':'Research assignment'})
    assert r.status_code==201,r.text
    return r.json()
