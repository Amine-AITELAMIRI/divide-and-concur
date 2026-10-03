"""Cancellable network transport. No automatic retries or provider fallback."""
import json
import os
import time
from urllib.parse import quote
import httpx
from pydantic import ValidationError
from .ai import AnalysisError, provider_info, enforce_limit, request_timeout
from .drafts import SYSTEM

class AsyncProvider:
    semantic_plan_protocol = True
    source_ledger_protocol = True
    def __init__(self, provider_id, http_client=None):
        from openai import AsyncOpenAI
        self.info=provider_info(provider_id)
        self.model=self.info['model']
        key=os.environ.get(self.info['key_env'],'').strip()
        if not key:
            raise AnalysisError(f"{self.info['label']} API key is not configured on the server. Fill {self.info['key_env']} in .env.local.")
        self.request_timeout=request_timeout()
        self.reasoning_effort=os.environ.get('ORGANIZER_GEMINI_REASONING_EFFORT','low')
        if self.reasoning_effort not in {'low','medium','high'}:
            raise AnalysisError('Gemini reasoning effort must be low, medium or high.')
        if provider_id=='gemini':
            self.key=key
            self.client=http_client or httpx.AsyncClient(timeout=httpx.Timeout(self.request_timeout,connect=10),follow_redirects=False)
        else:
            self.client=AsyncOpenAI(api_key=key,timeout=httpx.Timeout(self.request_timeout,connect=10),max_retries=0,http_client=http_client)

    async def close(self):
        if self.info['id']=='gemini':await self.client.aclose()
        else:await self.client.close()

    async def parse(self,schema,instruction,payload,on_progress=None):
        from openai import (AuthenticationError, PermissionDeniedError, NotFoundError, RateLimitError,
                            APITimeoutError, APIConnectionError, BadRequestError,
                            LengthFinishReasonError, ContentFilterFinishReasonError)
        self.last_usage=None
        from .planning import SYSTEM as PLANNING_SYSTEM
        system=PLANNING_SYSTEM if schema.__module__=='backend.planning' or payload.get('revision',{}).get('format_version')==3 else SYSTEM
        self.request_system=system
        images=payload.get('_page_images',[])
        payload={k:v for k,v in payload.items() if k!='_page_images'}
        text=json.dumps(payload,ensure_ascii=False,separators=(',',':'))
        enforce_limit(system+instruction+text+json.dumps(schema.model_json_schema()))
        content=[{'type':'input_text','text':text}]
        for page in images:
            content += [{'type':'input_text','text':f'Original PDF page {page["page"]}'},{'type':'input_image','image_url':page['data_url'],'detail':'high'}]
        messages=[{'role':'system','content':system+'\n'+instruction},{'role':'user','content':content if images else text}]
        try:
            if self.info['id']=='gemini':
                return await self._gemini_stream(schema,instruction,text,on_progress,images)
            result=await self._openai_stream(schema,messages,on_progress)
            self.last_usage=result.usage.model_dump() if getattr(result,'usage',None) else None
            if result.status!='completed' or result.output_parsed is None:
                raise AnalysisError('Provider returned incomplete, refused, or invalid output.')
            return schema.model_validate(result.output_parsed)
        except AnalysisError:
            raise
        except Exception as exc:
            if isinstance(exc,(AuthenticationError,PermissionDeniedError)):
                message='Authentication or permission failed. Check the selected provider credential and project access.'
            elif isinstance(exc,RateLimitError):
                if getattr(exc,'code',None)=='credit_balance_exhausted':
                    message='OpenAI API credits are exhausted. Add API credits in OpenAI billing before retrying.'
                elif getattr(exc,'code',None)=='insufficient_quota' or getattr(exc,'type',None)=='insufficient_quota':
                    message='OpenAI API billing quota is exhausted. Check your API balance and spending limits before retrying.'
                else:
                    message='Provider rate limit reached. Wait before retrying.'
            elif isinstance(exc,NotFoundError):
                message='Selected model is unavailable to this project or endpoint.'
            elif isinstance(exc,(APITimeoutError,httpx.TimeoutException)):
                message='Provider request timed out.'
            elif isinstance(exc,(APIConnectionError,httpx.TransportError)):
                message='Provider connection failed before a complete response arrived.'
            elif isinstance(exc,BadRequestError):
                message='Provider rejected the request. Check model and structured-output compatibility.'
            elif isinstance(exc,ValidationError):
                fields=['.'.join(map(str,e['loc']))+' ('+e['type']+')' for e in exc.errors(include_input=False,include_url=False)[:8]]
                message='Invalid structured output: '+'; '.join(fields)
            elif isinstance(exc,(LengthFinishReasonError,ContentFilterFinishReasonError)):
                message='Provider output was incomplete or filtered.'
            elif getattr(exc,'status_code',0) and 500<=exc.status_code<600:
                message=f'Provider service failure (HTTP {exc.status_code}). Retry later.'
            else:
                message='Provider returned invalid output.'
            raise AnalysisError(message) from None

    async def _openai_stream(self,schema,messages,on_progress):
        started=time.monotonic()
        last_update=0
        state={'transport':'responses_stream','received_characters':0,'chunks':0}
        def emit(stage,force=False):
            nonlocal last_update
            now=time.monotonic()
            if on_progress and (force or now-last_update>=.5):
                on_progress(stage,dict(state))
                last_update=now
        emit('Waiting for OpenAI response',True)
        async with self.client.responses.stream(model=self.model,input=messages,text_format=schema,
                max_output_tokens=24000,truncation='disabled',store=False) as stream:
            state['headers_seconds']=round(time.monotonic()-started,2)
            emit('Waiting for OpenAI text',True)
            completed=False
            async for event in stream:
                if event.type=='response.output_text.delta':
                    first=state['chunks']==0
                    state['received_characters']+=len(event.delta)
                    state['chunks']+=1
                    if first:state['first_text_seconds']=round(time.monotonic()-started,2)
                    emit('Receiving OpenAI response',first)
                elif event.type in ('response.failed','response.incomplete'):
                    usage=getattr(event.response,'usage',None)
                    self.last_usage=usage.model_dump() if usage else None
                    raise AnalysisError('Provider returned incomplete or failed output. No draft was applied.')
                elif event.type=='response.refusal.delta':
                    raise AnalysisError('Provider refused this request. No draft was applied.')
                elif event.type=='error':
                    raise AnalysisError('Provider stream reported an error. No draft was applied.')
                elif event.type=='response.completed':
                    completed=True
            if not completed:
                raise AnalysisError('Provider stream ended before a complete result arrived.')
            result=await stream.get_final_response()
        emit('Checking response format',True)
        return result

    @staticmethod
    def _http_error(status):
        if status in (401,403):message='Authentication or permission failed. Check the selected provider credential and project access.'
        elif status==429:message='Provider quota or rate limit reached. Check account limits before retrying.'
        elif status==404:message='Selected model is unavailable to this project or endpoint.'
        elif status==400:message='Provider rejected the request. Check model and structured-output compatibility.'
        elif status in (408,504):message='Provider request timed out.'
        elif 500<=status<600:message=f'Provider service failure (HTTP {status}). Retry later.'
        else:message='Provider rejected the request.'
        raise AnalysisError(message)

    async def _gemini_stream(self,schema,instruction,text,on_progress,images=None):
        from openai.lib._pydantic import to_strict_json_schema
        started=time.monotonic()
        last_update=0
        state={'transport':'native_stream','received_characters':0,'chunks':0}
        chunks=[]
        finished=False
        def emit(stage,force=False):
            nonlocal last_update
            now=time.monotonic()
            if on_progress and (force or now-last_update>=.5):
                on_progress(stage,dict(state))
                last_update=now
        emit('Waiting for Gemini response',True)
        body={'contents':[{'role':'user','parts':[{'text':text}]}],
              'systemInstruction':{'parts':[{'text':getattr(self,'request_system',SYSTEM)+'\n'+instruction}]},
              'generationConfig':{'maxOutputTokens':24000,'thinkingConfig':{'thinkingLevel':self.reasoning_effort},
                                  'responseMimeType':'application/json','responseJsonSchema':to_strict_json_schema(schema)}}
        for page in images or []:
            body['contents'][0]['parts'] += [{'text':f'Original PDF page {page["page"]}'},{'inlineData':{'mimeType':'image/png','data':page['data_url'].split(',',1)[1]}}]
        model=quote(self.model.removeprefix('models/'),safe='')
        url=f'https://generativelanguage.googleapis.com/v1beta/models/{model}:streamGenerateContent?alt=sse'
        def consume(lines):
            nonlocal finished
            data=json.loads('\n'.join(lines))
            if 'error' in data:self._http_error(int(data['error'].get('code',500)))
            if data.get('promptFeedback',{}).get('blockReason'):
                raise AnalysisError('Provider refused this request.')
            first=not chunks
            for candidate in data.get('candidates',[]):
                if candidate.get('index',0)!=0:continue
                for part in candidate.get('content',{}).get('parts',[]):
                    if part.get('text') and not part.get('thought'):
                        chunks.append(part['text'])
                        state['received_characters']+=len(part['text'])
                        state['chunks']+=1
                reason=candidate.get('finishReason')
                if reason:
                    if reason!='STOP':raise AnalysisError('Provider output was incomplete or filtered.')
                    finished=True
            if first and chunks:state['first_text_seconds']=round(time.monotonic()-started,2)
            if chunks:emit('Receiving Gemini response',first)
        async with self.client.stream('POST',url,headers={'x-goog-api-key':self.key},json=body) as response:
            if response.status_code!=200:self._http_error(response.status_code)
            state['headers_seconds']=round(time.monotonic()-started,2)
            emit('Waiting for Gemini text',True)
            event=[]
            async for line in response.aiter_lines():
                if not line:
                    if event:
                        consume(event)
                        event=[]
                        if finished:break
                elif line.startswith('data:'):
                    event.append(line[5:].lstrip(' '))
            if event and not finished:consume(event)
        if not finished or not chunks:
            raise AnalysisError('Provider stream ended before a complete result arrived.')
        emit('Checking response format',True)
        return schema.model_validate_json(''.join(chunks))
