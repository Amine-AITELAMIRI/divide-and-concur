"""Gemini transport and full pipeline tests: all HTTP responses are mocked."""
import json
import time
from types import SimpleNamespace
import httpx
import pytest
from fastapi.testclient import TestClient
from openai import OpenAI
from backend.ai import GeminiProvider,Understanding,AnalysisError,create_provider,provider_info
from backend.app import create_app as secured_create_app
from functools import partial
create_app = partial(secured_create_app, auth_required=False)
from .fixtures import FixtureProvider


def install_transport(monkeypatch,handler):
    monkeypatch.setenv('GEMINI_API_KEY','test-gemini-key')
    monkeypatch.setenv('OPENAI_API_KEY','test-openai-key')
    monkeypatch.setenv('OPENAI_BASE_URL','https://unused-openai-proxy.invalid')
    monkeypatch.setattr('openai.OpenAI',lambda **kw: OpenAI(http_client=httpx.Client(transport=httpx.MockTransport(handler)),**kw))
    return GeminiProvider()


def completion(content,finish='stop',refusal=None):
    return {'id':'mock-completion','object':'chat.completion','created':1,'model':'gemini-3.8-flash',
            'choices':[{'index':0,'finish_reason':finish,'message':{'role':'assistant','content':content,'refusal':refusal}}]}


def test_gemini_real_sdk_parsing_pinned_destination_and_separate_credential(monkeypatch):
    captured=[]
    result=Understanding(requirements=[],dependencies=[],caveats=['Exact structured result'])
    def handler(request):
        captured.append(request)
        return httpx.Response(200,json=completion(result.model_dump_json()))
    provider=install_transport(monkeypatch,handler)
    parsed=provider.parse(Understanding,'Extract references.',{'source':'Beginning.\nSentinel at end of complete input.'})
    assert parsed==result
    request=captured[0]
    body=json.loads(request.content)
    assert str(request.url)=='https://generativelanguage.googleapis.com/v1beta/openai/chat/completions'
    assert request.headers['Authorization']=='Bearer test-gemini-key'
    assert body['model']=='gemini-3.8-flash'
    assert body['response_format']['type']=='json_schema'
    assert body['response_format']['json_schema']['strict'] is True
    assert 'Sentinel at end of complete input.' in body['messages'][1]['content']
    assert body['max_tokens']==24000
    assert body['reasoning_effort']=='low'
    assert 'truncation' not in body and 'store' not in body


@pytest.mark.parametrize('response,expected',[
    (completion('{"requirements":[]}',finish='length'),'incomplete'),
    (completion(None,refusal='Mock refusal'),'refused'),
    (completion('not JSON'),'json_invalid'),
    ({'id':'empty','object':'chat.completion','created':1,'model':'gemini-3.8-flash','choices':[]},'no result'),
    (completion(None),'no structured result'),
])
def test_gemini_incomplete_refusal_and_invalid_output(monkeypatch,response,expected):
    provider=install_transport(monkeypatch,lambda request:httpx.Response(200,json=response))
    with pytest.raises(AnalysisError,match=expected):provider.parse(Understanding,'test',{})


@pytest.mark.parametrize('status,expected',[(401,'authentication'),(403,'permission'),(404,'model was not found'),(429,'quota or rate limit'),(400,'rejected'),(500,'service returned HTTP 500')])
def test_gemini_errors_are_actionable_and_do_not_expose_raw_provider_responses(monkeypatch,status,expected):
    attempts=[]
    def handler(request):
        attempts.append(request)
        return httpx.Response(status,json={'error':{'message':'private provider body test-gemini-key','code':status}})
    provider=install_transport(monkeypatch,handler)
    with pytest.raises(AnalysisError,match=expected) as exc:provider.parse(Understanding,'test',{})
    assert 'private provider body' not in str(exc.value) and 'test-gemini-key' not in str(exc.value)
    assert len(attempts)==1 # No network retry or paid/model/provider fallback.


@pytest.mark.parametrize('transport_error,expected',[(httpx.ReadTimeout,'timeout'),(httpx.ConnectError,'connection failed')])
def test_gemini_transport_failures(monkeypatch,transport_error,expected):
    def handler(request):raise transport_error('private transport details',request=request)
    provider=install_transport(monkeypatch,handler)
    with pytest.raises(AnalysisError,match=expected):provider.parse(Understanding,'test',{})


def test_gemini_preflight_limit_runs_before_http(monkeypatch):
    attempts=[]
    provider=install_transport(monkeypatch,lambda request: attempts.append(request))
    monkeypatch.setenv('ORGANIZER_INPUT_TOKENS','10')
    with pytest.raises(AnalysisError,match='Nothing was truncated'):
        provider.parse(Understanding,'test',{'source':'Full assignment '*100})
    assert attempts==[]


def test_missing_gemini_key_never_reuses_openai_key(monkeypatch):
    monkeypatch.delenv('GEMINI_API_KEY',raising=False)
    monkeypatch.setenv('OPENAI_API_KEY','test-openai-key')
    monkeypatch.setenv('ORGANIZER_PROVIDER','gemini')
    with pytest.raises(AnalysisError,match='Fill GEMINI_API_KEY'):create_provider()
    assert provider_info()['id']=='gemini'
    assert provider_info()['key_configured'] is False
    monkeypatch.setenv('ORGANIZER_PROVIDER','unsupported')
    with pytest.raises(AnalysisError,match='Unsupported AI provider'):create_provider()


def test_status_and_missing_key_with_gemini_default(tmp_path,data,monkeypatch):
    monkeypatch.setenv('ORGANIZER_PROVIDER','gemini')
    monkeypatch.setenv('ORGANIZER_MODEL','gpt-6-astra')
    monkeypatch.setenv('ORGANIZER_GEMINI_MODEL','gemini-3.8-flash')
    monkeypatch.setenv('OPENAI_API_KEY','test-openai-key')
    monkeypatch.delenv('GEMINI_API_KEY',raising=False)
    with TestClient(create_app(tmp_path)) as c:
        status=c.get('/api/status')
        assert status.json()['provider']=='gemini'
        assert status.json()['model']=='gemini-3.8-flash'
        assert status.json()['key_configured'] is False
        assert status.json()['providers'][0]['key_configured'] is True
        assert 'test-openai-key' not in status.text
        p=c.post('/api/projects',files={'file':('a.pdf',data)}).json()
        r=c.post(f"/api/projects/{p['id']}/analysis",json={'expected_revision':1})
        assert r.status_code==422 and 'GEMINI_API_KEY' in r.text
        assert c.get('/api/projects/'+p['id']).json()['jobs']==[]


@pytest.mark.parametrize('selected',['gemini','openai'])
def test_explicit_provider_runs_same_pipeline_and_is_recorded(tmp_path,data,monkeypatch,selected):
    import backend.app as app_module
    monkeypatch.setenv('ORGANIZER_PROVIDER','gemini')
    selected_ids=[]
    def factory(provider_id):
        selected_ids.append(provider_id)
        return FixtureProvider()
    monkeypatch.setattr(app_module,'AsyncProvider',factory)
    with TestClient(create_app(tmp_path)) as c:
        p=c.post('/api/projects',files={'file':('a.pdf',data)}).json()
        base='/api/projects/'+p['id']
        assert c.post(base+'/analysis',json={'expected_revision':1,'provider':'unknown'}).status_code==422
        assert c.post(base+'/analysis',json={'expected_revision':1,'provider':selected}).status_code==202
        for _ in range(100):
            state=c.get(base).json()
            if state['jobs'][0]['status']!='running':break
            time.sleep(.02)
        assert selected_ids==[selected]
        assert state['jobs'][0]['status']=='completed'
        assert state['current_revision']==2 and state['approved_revision'] is None
        assert json.loads(state['jobs'][0]['details'])['provider']['id']==selected


def test_gemini_validation_errors_identify_fields_without_returning_input(monkeypatch):
    invalid = {'requirements': [], 'dependencies': [], 'caveats': [123456789]}
    provider=install_transport(monkeypatch,lambda request:httpx.Response(200,json=completion(json.dumps(invalid))))
    with pytest.raises(AnalysisError,match=r'caveats.0.*string_type') as exc:
        provider.parse(Understanding,'test',{})
    assert '123456789' not in str(exc.value)


@pytest.mark.parametrize('category',['shared','context'])
def test_gemini_accepts_zero_effort_for_non_work_source_categories(monkeypatch,source,category):
    p=source.passages[0]
    data={'requirements':[{'id':'heading','refs':[{'passage_id':p.id,'start':0,'end':len(p.text)}],
          'context_refs':[],'category':category,'owner':None,'effort':0,'rationale':'','inseparable':False,'needs_review':False}],
          'dependencies':[],'caveats':[]}
    provider=install_transport(monkeypatch,lambda request:httpx.Response(200,json=completion(json.dumps(data))))
    assert provider.parse(Understanding,'test',{}).requirements[0].effort==0


def test_zero_effort_assignable_work_is_still_rejected(source):
    from backend.models import Requirement,SourceRange
    from pydantic import ValidationError
    p=source.passages[0]
    with pytest.raises(ValidationError,match='positive relative effort'):
        Requirement(id='r',refs=[SourceRange(passage_id=p.id,start=0,end=len(p.text))],category='assignable',owner='member-1',effort=0)


def test_gemini_reasoning_effort_is_configurable_and_validated(monkeypatch):
    monkeypatch.setenv('ORGANIZER_GEMINI_REASONING_EFFORT','medium')
    requests=[]
    def handler(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200,json=completion(Understanding(requirements=[],dependencies=[],caveats=[]).model_dump_json()))
    provider=install_transport(monkeypatch,handler)
    provider.parse(Understanding,'test',{})
    assert requests[0]['reasoning_effort']=='medium'
    monkeypatch.setenv('ORGANIZER_GEMINI_REASONING_EFFORT','unsupported')
    with pytest.raises(AnalysisError,match='low, medium or high'):GeminiProvider()
