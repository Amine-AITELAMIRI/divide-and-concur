import asyncio
import threading
import time
from types import SimpleNamespace
import pytest
from fastapi.testclient import TestClient
from backend.ai import analyze, AnalysisError, enforce_limit, OpenAIProvider, Understanding, Review, CandidateReview
from backend.models import Source, Revision
from backend.app import create_app as secured_create_app
from functools import partial
create_app = partial(secured_create_app, auth_required=False)
from .fixtures import FixtureProvider, manual_revision, assignment_pdf


def test_pipeline_three_candidates_and_coherence_first(source):
    base=manual_revision(source)
    provider=FixtureProvider()
    result,details=analyze(source,base,provider)
    assert provider.calls==['Understanding','Candidates','Review']
    assert len(details['candidates'])==3
    assert details['selected']=='coherent'
    assert details['ranking'][0]['candidate']=='coherent'
    assert result.members==base.members
    from backend.validation import metrics, validate
    assert not metrics(result)['handoffs']
    assert validate(result,source,final=True)==[]
    # Source text length has no role in weights; fixture design uses difficulty weights 3/2/5/2.
    assert sorted(r.effort for r in result.requirements if r.category=='assignable')==[2,2,3,5]

@pytest.mark.parametrize('defect,success',[('repair',True),('invalid',False)])
def test_one_repair_maximum(source,defect,success):
    provider=FixtureProvider(defect)
    if success:
        result,details=analyze(source,manual_revision(source),provider)
        assert details['repaired']
    else:
        with pytest.raises(AnalysisError,match='after one repair'):
            analyze(source,manual_revision(source),provider)
    assert provider.calls.count('Bundle')==1


def test_review_omissions_trigger_repair(source):
    class Omission(FixtureProvider):
        def parse(self,schema,instruction,payload):
            if schema is Review:
                result=super().parse(schema,instruction,payload)
                result.omissions=['Omitted deadline in shared rules.']
                return result
            return super().parse(schema,instruction,payload)
    provider=Omission()
    with pytest.raises(AnalysisError,match='Omitted deadline'):
        analyze(source,manual_revision(source),provider)
    assert provider.calls.count('Bundle')==1


def test_limit_no_silent_truncation(monkeypatch):
    monkeypatch.setenv('ORGANIZER_INPUT_TOKENS','10')
    with pytest.raises(AnalysisError,match='Nothing was truncated'):
        enforce_limit('long assignment text '*100)

@pytest.mark.parametrize('response,message',[
    (SimpleNamespace(status='incomplete',output=[],output_parsed=None),'incomplete'),
    (SimpleNamespace(status='completed',output=[SimpleNamespace(content=[SimpleNamespace(type='refusal')])],output_parsed=None),'refused'),
    (SimpleNamespace(status='completed',output=[],output_parsed=None),'no structured')])
def test_provider_incomplete_refusal_without_network(response,message):
    provider=object.__new__(OpenAIProvider)
    provider.model='gpt-6-astra'
    calls=[]
    def parse(**kw):
        calls.append(kw)
        return response
    provider.client=SimpleNamespace(responses=SimpleNamespace(parse=parse))
    with pytest.raises(AnalysisError,match=message):provider.parse(Understanding,'test',{})
    assert calls[0]['model']=='gpt-6-astra'
    assert calls[0]['truncation']=='disabled' and calls[0]['store'] is False


def test_analysis_never_overrides_intervening_edits(tmp_path,data):
    entered=threading.Event()
    release=threading.Event()
    class Slow(FixtureProvider):
        def parse(self,schema,instruction,payload):
            from backend.planning import Plan
            if schema is Plan:
                entered.set()
                release.wait(5)
            return super().parse(schema,instruction,payload)
    with TestClient(create_app(tmp_path,provider_factory=Slow)) as c:
        p=c.post('/api/projects',files={'file':('a.pdf',data)}).json()
        base='/api/projects/'+p['id']
        assert c.post(base+'/analysis',json={'expected_revision':1}).status_code==202
        assert entered.wait(3)
        assert c.post(base+'/analysis',json={'expected_revision':1}).status_code==409
        r=c.put(base+'/revision',json={'expected_revision':1,'revision':p['revision']})
        assert r.status_code==200
        release.set()
        for _ in range(100):
            state=c.get(base).json()
            if state['jobs'][0]['status']!='running':break
            time.sleep(.02)
        assert state['current_revision']==2
        assert state['jobs'][0]['status']=='stale'
        assert state['revision']==p['revision']


def test_failure_preserves_revision_and_allows_retry(tmp_path,data):
    providers=iter([FixtureProvider('failure'),FixtureProvider()])
    with TestClient(create_app(tmp_path,provider_factory=lambda:next(providers))) as c:
        p=c.post('/api/projects',files={'file':('a.pdf',data)}).json()
        base='/api/projects/'+p['id']
        for expected_status in ('failed','completed'):
            assert c.post(base+'/analysis',json={'expected_revision':1}).status_code==202
            for _ in range(100):
                state=c.get(base).json()
                if state['jobs'][0]['status']!='running':break
                time.sleep(.02)
            assert state['jobs'][0]['status']==expected_status
            if expected_status=='failed':assert state['current_revision']==1
        assert state['current_revision']==2


def test_provider_timeout_configuration_without_live_calls(monkeypatch):
    import openai
    configs=[]
    monkeypatch.setenv('OPENAI_API_KEY','unit-test-placeholder')
    monkeypatch.setattr(openai,'OpenAI',lambda **kwargs: configs.append(kwargs) or SimpleNamespace())
    monkeypatch.delenv('ORGANIZER_REQUEST_TIMEOUT_SECONDS',raising=False)
    OpenAIProvider()
    assert configs[-1]=={'timeout':600.0,'max_retries':0}
    monkeypatch.setenv('ORGANIZER_REQUEST_TIMEOUT_SECONDS','900')
    OpenAIProvider()
    assert configs[-1]['timeout']==900
    for value in ('bad','0','-1','nan','inf'):
        monkeypatch.setenv('ORGANIZER_REQUEST_TIMEOUT_SECONDS',value)
        with pytest.raises(AnalysisError,match='positive number'):OpenAIProvider()


def test_provider_distinguishes_timeout_from_connection_failure():
    import httpx
    from openai import APITimeoutError,APIConnectionError
    request=httpx.Request('POST','https://api.openai.com/v1/responses')
    for exc,expected in [(APITimeoutError(request=request),'600-second timeout'),(APIConnectionError(request=request),'connection failed')]:
        provider=object.__new__(OpenAIProvider)
        provider.model='gpt-6-astra'
        provider.request_timeout=600
        def fail(**kwargs):raise exc
        provider.client=SimpleNamespace(responses=SimpleNamespace(parse=fail))
        with pytest.raises(AnalysisError,match=expected):provider.parse(Understanding,'test',{})


@pytest.mark.parametrize('code,error_type,expected',[
    ('credit_balance_exhausted','insufficient_quota','credit balance is exhausted'),
    ('insufficient_quota','insufficient_quota','quota is exhausted'),
    ('rate_limit_exceeded','tokens','rate limit exceeded'),
    ('unknown',None,'without a recognized')])
def test_provider_classifies_billing_separately_from_temporary_rate_limits(code,error_type,expected):
    import httpx
    from openai import RateLimitError
    request=httpx.Request('POST','https://api.openai.com/v1/responses')
    response=httpx.Response(429,request=request)
    exc=RateLimitError('failure',response=response,body={'code':code,'type':error_type})
    provider=object.__new__(OpenAIProvider)
    provider.model='gpt-6-astra'
    def fail(**kwargs):raise exc
    provider.client=SimpleNamespace(responses=SimpleNamespace(parse=fail))
    with pytest.raises(AnalysisError,match=expected):provider.parse(Understanding,'test',{})


def test_proposal_can_retain_review_flags_but_cannot_be_approved(source):
    from backend.validation import validate,metrics
    class Flagged(FixtureProvider):
        def parse(self,schema,instruction,payload):
            result=super().parse(schema,instruction,payload)
            if schema is Understanding:
                result.requirements[0].needs_review=True
                result.requirements[0].effort=0
            return result
    base=manual_revision(source)
    base.extraction_acknowledged=False
    result,details=analyze(source,base,Flagged())
    assert result.requirements[0].needs_review
    assert result.extraction_acknowledged is False
    assert result.requirements[0].id in metrics(result)['unresolved']
    assert validate(result,source,final=True,require_review=False)==[]
    approval_errors=validate(result,source,final=True)
    assert any('needs review' in e for e in approval_errors)
    assert not any('acknowledge extraction' in e for e in approval_errors)  # Generic formatting is informational.
