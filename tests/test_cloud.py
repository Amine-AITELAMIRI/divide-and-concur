import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from backend.app import create_app
from backend.ai import AnalysisError
from backend.budget import Budget
from backend.database import PostgresConnection, Row
from backend.object_storage import ObjectStorage
from backend.store import Store


def test_budget_is_atomic_persists_and_does_not_refund_unknown_usage(tmp_path,monkeypatch):
    monkeypatch.setenv('ORGANIZER_AI_MONTHLY_BUDGET_USD','0.40')
    store=Store(tmp_path)
    budget=Budget(store)
    def reserve(_):
        try:return budget.reserve('openai','gpt-6-luna')
        except AnalysisError:return None
    with ThreadPoolExecutor(8) as pool: ids=list(filter(None,pool.map(reserve,range(8))))
    assert len(ids)==2
    budget.settle(ids[0],None)
    with pytest.raises(AnalysisError):Budget(Store(tmp_path)).reserve('openai','gpt-6-luna')
    budget.settle(ids[0],{'input_tokens':1000,'output_tokens':1000})
    with store.connect() as c:assert c.execute('SELECT amount FROM ai_spend WHERE id=?',(ids[0],)).fetchone()[0]==625
    # Settling twice cannot reduce recorded charges a second time.
    budget.settle(ids[0],{'input_tokens':0,'output_tokens':0})
    with store.connect() as c:assert c.execute('SELECT amount FROM ai_spend WHERE id=?',(ids[0],)).fetchone()[0]==625
    with pytest.raises(AnalysisError):budget.reserve('gemini','another-model')


def test_proxy_origin_and_cleanup_are_explicit(tmp_path,monkeypatch):
    monkeypatch.setenv('ORGANIZER_PUBLIC_ORIGIN','https://organizer.example.com, https://pilot.example.com/')
    monkeypatch.setenv('ORGANIZER_CLEANUP_SECRET','test-only-secret')
    with TestClient(create_app(tmp_path)) as client:
        assert client.get('/api/health',headers={'Origin':'https://organizer.example.com'}).status_code==200
        assert client.get('/api/health',headers={'Origin':'https://pilot.example.com'}).status_code==200
        assert client.get('/api/health',headers={'Origin':'https://organizer.example.com.evil.example'}).status_code==403
        assert client.get('/api/health',headers={'Origin':'https://evil.example','X-Forwarded-Host':'evil.example'}).status_code==403
        assert client.post('/api/internal/cleanup').status_code==404
        assert client.post('/api/internal/cleanup',headers={'Authorization':'Bearer test-only-secret'}).status_code==200


def test_private_objects_delete_all_pages_and_redact_errors():
    objects={f'{n}.zip':b'zip' for n in range(205)}
    calls=[]
    def transport(request):
        calls.append(request)
        if request.method=='POST':return httpx.Response(200,json=[{'name':n} for n in list(objects)[:100]])
        for prefix in json.loads(request.content)['prefixes']:objects.pop(prefix.split('/')[-1])
        return httpx.Response(200,json={})
    storage=ObjectStorage('https://example.supabase.co','server-secret',client=httpx.Client(transport=httpx.MockTransport(transport)))
    storage.delete_project('a'*32)
    assert not objects and len(calls)==7
    with pytest.raises(ValueError):storage.get('../private','original.pdf')
    storage.client=httpx.Client(transport=httpx.MockTransport(lambda _:httpx.Response(403,text='server-secret')))
    with pytest.raises(RuntimeError,match='403') as error:storage.get('a'*32,'original.pdf')
    assert 'server-secret' not in str(error.value)


def test_postgres_parameters_and_row_compatibility():
    class Connection:
        def execute(self,sql,params=()):return sql,params
    c=PostgresConnection(Connection())
    assert c.execute("SELECT '?' WHERE id=?",('unsafe?value',))==("SELECT '?' WHERE id=%s",('unsafe?value',))
    assert 'pg_advisory_xact_lock' in c.execute('BEGIN IMMEDIATE')[0]
    row=Row([('id','abc'),('name','Test')])
    assert row[0]==row['id']=='abc'
