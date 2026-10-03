import asyncio
import json
import httpx
import pytest
from backend.async_provider import AsyncProvider
from backend.ai import AnalysisError
from backend.drafts import Audit


def setup(monkeypatch,handler):
    monkeypatch.setenv('GEMINI_API_KEY','test-only-gemini')
    monkeypatch.setenv('OPENAI_API_KEY','test-only-openai')
    monkeypatch.setenv('OPENAI_BASE_URL','https://unrelated.invalid')
    return AsyncProvider('gemini',http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def event(text='',finish=None,thought=False):
    candidate={'index':0,'content':{'parts':[{'text':text,'thought':thought}]}}
    if finish:candidate['finishReason']=finish
    return ('data: '+json.dumps({'candidates':[candidate]})+'\n\n').encode()


class Stream(httpx.AsyncByteStream):
    def __init__(self,chunks):
        self.chunks=chunks
        self.closed=False
    async def __aiter__(self):
        for chunk in self.chunks:yield chunk
    async def aclose(self):self.closed=True


def test_native_stream_schema_credentials_and_progress(monkeypatch):
    calls=[]
    updates=[]
    raw=event('private reasoning',thought=True)+event('{"findings":[],')+event('"summary":"Checked"}','STOP')
    # Byte chunks deliberately split SSE boundaries and JSON fields.
    stream=Stream([raw[i:i+7] for i in range(0,len(raw),7)])
    def handler(request):
        calls.append(request)
        return httpx.Response(200,stream=stream)
    provider=setup(monkeypatch,handler)
    async def run():
        try:return await provider.parse(Audit,'test',{'source':'END_SENTINEL'},lambda stage,data:updates.append((stage,data)))
        finally:await provider.close()
    assert asyncio.run(run()).summary=='Checked'
    assert stream.closed and len(calls)==1
    assert str(calls[0].url)=='https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:streamGenerateContent?alt=sse'
    assert calls[0].headers['x-goog-api-key']=='test-only-gemini'
    assert 'Authorization' not in calls[0].headers and 'test-only' not in str(calls[0].url)
    body=json.loads(calls[0].content)
    assert 'END_SENTINEL' in body['contents'][0]['parts'][0]['text']
    assert body['generationConfig']['responseMimeType']=='application/json'
    assert 'summary' in body['generationConfig']['responseJsonSchema']['properties']
    assert body['generationConfig']['thinkingConfig']=={'thinkingLevel':'low'}
    assert updates[0][0]=='Waiting for Gemini response'
    assert any(stage=='Receiving Gemini response' for stage,_ in updates)
    assert updates[-1][1]['received_characters']==len('{"findings":[],"summary":"Checked"}')
    assert updates[-1][1]['first_text_seconds']>=0
    assert 'private' not in json.dumps(updates)


@pytest.mark.parametrize('status,expected',[(401,'Authentication'),(403,'permission'),(404,'unavailable'),(429,'quota'),(400,'rejected'),(503,'service failure'),(504,'timed out')])
def test_async_errors_no_retry_or_secret_leak(monkeypatch,status,expected):
    calls=[]
    def handler(request):
        calls.append(request)
        return httpx.Response(status,json={'error':{'message':'private test-only-gemini','code':status}})
    provider=setup(monkeypatch,handler)
    async def run():
        try:await provider.parse(Audit,'test',{})
        finally:await provider.close()
    with pytest.raises(AnalysisError,match=expected) as exc:asyncio.run(run())
    assert 'private' not in str(exc.value) and 'test-only' not in str(exc.value)
    assert len(calls)==1


@pytest.mark.parametrize('raw,expected',[
    (event('{"findings":[],"summary":"valid but unfinished"}'),'stream ended'),
    (event('{"findings":[],','MAX_TOKENS'),'incomplete'),
    (event('not json','STOP'),'Invalid structured'),
    (b'data: not json\n\n','invalid output'),
    (b'data: {"error":{"code":503,"message":"private"}}\n\n','service failure'),
    (b'data: {"promptFeedback":{"blockReason":"SAFETY"}}\n\n','refused'),
])
def test_rejects_truncated_invalid_and_blocked_streams(monkeypatch,raw,expected):
    stream=Stream([raw])
    provider=setup(monkeypatch,lambda request:httpx.Response(200,stream=stream))
    async def run():
        try:await provider.parse(Audit,'test',{})
        finally:await provider.close()
    with pytest.raises(AnalysisError,match=expected):asyncio.run(run())
    assert stream.closed


@pytest.mark.parametrize('mode',['cancel','timeout'])
def test_partial_stream_is_closed_on_cancellation_or_deadline(monkeypatch,mode):
    entered=None
    class Hanging(Stream):
        async def __aiter__(self):
            yield event('{"findings":[],')
            entered.set()
            await asyncio.sleep(30)
    stream=Hanging([])
    provider=setup(monkeypatch,lambda request:httpx.Response(200,stream=stream))
    async def run():
        nonlocal entered
        entered=asyncio.Event()
        try:
            if mode=='cancel':
                task=asyncio.create_task(provider.parse(Audit,'test',{}))
                await entered.wait()
                task.cancel()
                with pytest.raises(asyncio.CancelledError):await task
            else:
                with pytest.raises(TimeoutError):
                    async with asyncio.timeout(.02):await provider.parse(Audit,'test',{})
        finally:await provider.close()
    asyncio.run(run())
    assert stream.closed


@pytest.mark.parametrize('code,kind,expected',[
    ('credit_balance_exhausted','insufficient_quota','API credits are exhausted'),
    ('insufficient_quota','insufficient_quota','billing quota is exhausted'),
    ('rate_limit_exceeded','rate_limit_error','rate limit reached'),
])
def test_openai_luna_distinguishes_credits_from_rate_limits(monkeypatch,code,kind,expected):
    monkeypatch.setenv('OPENAI_API_KEY','test-only-openai')
    monkeypatch.setenv('ORGANIZER_MODEL','gpt-6-luna')
    monkeypatch.delenv('OPENAI_BASE_URL',raising=False)
    calls=[]
    def handler(request):
        calls.append(request)
        return httpx.Response(429,json={'error':{'code':code,'type':kind,'message':'private test-only-openai'}})
    provider=AsyncProvider('openai',http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    async def run():
        try:await provider.parse(Audit,'test',{})
        finally:await provider.close()
    with pytest.raises(AnalysisError,match=expected) as exc:asyncio.run(run())
    assert 'private' not in str(exc.value) and 'test-only' not in str(exc.value)
    assert len(calls)==1
    assert str(calls[0].url)=='https://api.openai.com/v1/responses'
    body=json.loads(calls[0].content)
    assert body['model']=='gpt-6-luna' and body['store'] is False


def openai_events(text='{"findings":[],"summary":"Checked"}',terminal='completed'):
    def sse(kind,**data):
        return ('data: '+json.dumps({'type':kind,**data})+'\n\n').encode()
    response={'id':'resp_fixture','object':'response','created_at':1,'status':'in_progress',
              'model':'gpt-6-luna','output':[],'parallel_tool_calls':False,'tools':[],'tool_choice':'auto'}
    item={'id':'msg_fixture','type':'message','role':'assistant','status':'in_progress','content':[]}
    part={'type':'output_text','text':'','annotations':[],'logprobs':[]}
    prefix=[sse('response.created',response=response),
            sse('response.output_item.added',output_index=0,item=item),
            sse('response.content_part.added',output_index=0,content_index=0,item_id=item['id'],part=part),
            sse('response.output_text.delta',output_index=0,content_index=0,item_id=item['id'],delta=text)]
    if terminal:
        response={**response,'status':terminal,'output':[{**item,'status':'completed','content':[{**part,'text':text}]}],
                  'usage':{'input_tokens':10,'output_tokens':20,'total_tokens':30}}
        prefix.append(sse('response.'+terminal,response=response))
    return prefix


def openai_setup(monkeypatch,handler):
    monkeypatch.setenv('OPENAI_API_KEY','test-only-openai')
    monkeypatch.delenv('OPENAI_BASE_URL',raising=False)
    return AsyncProvider('openai',http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def test_openai_stream_progress_schema_and_configured_timeout(monkeypatch):
    monkeypatch.setenv('ORGANIZER_REQUEST_TIMEOUT_SECONDS','321')
    raw=b''.join(openai_events())
    stream=Stream([raw[i:i+11] for i in range(0,len(raw),11)])
    calls=[]
    updates=[]
    def handler(request):
        calls.append(request)
        return httpx.Response(200,stream=stream,headers={'content-type':'text/event-stream'})
    provider=openai_setup(monkeypatch,handler)
    async def run():
        try:return await provider.parse(Audit,'test',{'source':'END_SENTINEL'},lambda stage,data:updates.append((stage,data)))
        finally:await provider.close()
    assert asyncio.run(run()).summary=='Checked'
    assert stream.closed and len(calls)==1
    body=json.loads(calls[0].content)
    assert body['stream'] is True and body['store'] is False and body['truncation']=='disabled'
    assert 'END_SENTINEL' in json.dumps(body['input'])
    assert body['text']['format']['strict'] is True
    assert calls[0].extensions['timeout']['read']==321
    assert provider.last_usage['output_tokens']==20
    assert updates[0][0]=='Waiting for OpenAI response'
    assert any(stage=='Receiving OpenAI response' for stage,_ in updates)
    assert updates[-1][1]['received_characters']==len('{"findings":[],"summary":"Checked"}')
    assert updates[-1][1]['first_text_seconds']>=0
    assert 'END_SENTINEL' not in json.dumps(updates)


@pytest.mark.parametrize('terminal,text,expected',[
    (None,'{"findings":[],"summary":"Valid but unfinished"}','stream ended'),
    ('incomplete','{"findings":[],','incomplete'),
    ('failed','{"findings":[],','failed'),
    ('completed','not json','Invalid structured'),
])
def test_openai_rejects_incomplete_or_invalid_stream(monkeypatch,terminal,text,expected):
    stream=Stream(openai_events(text,terminal))
    provider=openai_setup(monkeypatch,lambda r:httpx.Response(200,stream=stream))
    async def run():
        try:await provider.parse(Audit,'test',{})
        finally:await provider.close()
    with pytest.raises(AnalysisError,match=expected):asyncio.run(run())
    assert stream.closed


@pytest.mark.parametrize('mode',['cancel','timeout'])
def test_openai_partial_stream_closes_on_cancel_or_deadline(monkeypatch,mode):
    entered=None
    class Hanging(Stream):
        async def __aiter__(self):
            for event in openai_events('{"findings":[],',None):yield event
            entered.set()
            await asyncio.sleep(30)
    stream=Hanging([])
    provider=openai_setup(monkeypatch,lambda r:httpx.Response(200,stream=stream))
    async def run():
        nonlocal entered
        entered=asyncio.Event()
        try:
            if mode=='cancel':
                task=asyncio.create_task(provider.parse(Audit,'test',{}))
                await entered.wait()
                task.cancel()
                with pytest.raises(asyncio.CancelledError):await task
            else:
                # Start the deadline after a stream exists; SDK setup can exceed
                # 30 ms on a busy machine and is not what this test exercises.
                task=asyncio.create_task(provider.parse(Audit,'test',{}))
                await asyncio.wait_for(entered.wait(),5)
                with pytest.raises(TimeoutError):
                    async with asyncio.timeout(.03):await task
        finally:await provider.close()
    asyncio.run(run())
    assert stream.closed


@pytest.mark.parametrize('provider_id',['openai','gemini'])
def test_original_page_images_use_native_vision_parts_not_json_text(monkeypatch,provider_id):
    calls=[]
    def handler(request):
        calls.append(request)
        raw=openai_events() if provider_id=='openai' else [event('{"findings":[],"summary":"Checked"}','STOP')]
        return httpx.Response(200,stream=Stream(raw))
    provider=(openai_setup if provider_id=='openai' else setup)(monkeypatch,handler)
    async def run():
        try:return await provider.parse(Audit,'Inspect original',{'source':'kept','_page_images':[{'page':3,'data_url':'data:image/png;base64,IMAGE_SENTINEL'}]})
        finally:await provider.close()
    asyncio.run(run())
    body=json.loads(calls[0].content)
    parts=body['input'][1]['content'] if provider_id=='openai' else body['contents'][0]['parts']
    assert 'IMAGE_SENTINEL' not in parts[0]['text']
    assert 'IMAGE_SENTINEL' in json.dumps(parts[-1])
    assert 'Original PDF page 3' in parts[-2]['text']
