import os
from backend.app import create_app as secured_create_app
from functools import partial
create_app = partial(secured_create_app, auth_required=True)
from tests.fixtures import FixtureProvider
# Test-only entrypoint. Uses isolated data, no credentials and no network provider.
os.environ.pop('OPENAI_API_KEY',None)
app=create_app(os.environ.get('ORGANIZER_DATA_DIR','.data-e2e'),provider_factory=FixtureProvider)
