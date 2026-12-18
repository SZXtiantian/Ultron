"""OpenAI-compatible chat completion transport; credentials remain in the kernel."""
import asyncio
import json
import time
from urllib import error, parse, request
from agentic.adapters.llm.images import provider_messages
from agentic.sdk.errors import AgenticError


class Completions:
    def __init__(self, config):
        self.config = config

    async def chat(self, messages):
        request_task = asyncio.create_task(asyncio.to_thread(self._request, messages))
        try:
            return await asyncio.shield(request_task)
        except asyncio.CancelledError:
            # urllib cannot abort a thread safely. Hold the scheduler resource until it actually settles.
            await asyncio.gather(request_task, return_exceptions=True)
            raise

    def _request(self, messages, on_delta=None, *, json_mode=False, max_tokens=None, verification=False, root_plan=False):
        from agentic.sdk.contracts import CONTRACTS
        messages=CONTRACTS['llm.chat'].inputs({'messages':messages})['messages']
        key = self.config.api_key()
        model = self.config.llm.get("model", "")
        base = self.config.llm.get("base_url", "").rstrip("/")
        url = parse.urlparse(base)
        if not key or not model:
            raise AgenticError("llm_not_configured", "Configure llm.model and its API key")
        if url.scheme != "https" and not (url.scheme == "http" and url.hostname in {"127.0.0.1", "localhost", "::1"}):
            raise AgenticError("llm_url", "Use HTTPS or a loopback HTTP endpoint")
        if url.username or url.password or url.query or url.fragment:
            raise AgenticError("llm_url", "LLM base URL cannot contain credentials, query or fragment")
        body={"model":model,"messages":provider_messages(self.config.root, messages),"stream":on_delta is not None}
        if on_delta is not None:body['stream_options']={'include_usage':True}
        if max_tokens is not None:
            body['max_tokens'] = max_tokens
        if json_mode:body['response_format']={'type':'json_object'}
        if root_plan and url.hostname=='api.deepseek.com' and model=='deepseek-flash':
            body['thinking']={'type':'disabled'}
        payload = json.dumps(body).encode()
        req = request.Request(base + "/chat/completions", data=payload,
                              headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        # No automatic redirects: never forward a provider credential to another endpoint.
        class NoRedirect(request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None
        handlers = [NoRedirect]
        if not self.config.llm.get('use_env_proxy', True):
            handlers.insert(0, request.ProxyHandler({}))
        try:
            timeout = None if verification else self.config.llm_timeout
            with request.build_opener(*handlers).open(req, timeout=timeout) as response:
                if on_delta is not None:
                    chunks=[];total=0;started=time.monotonic();usage={};finished=False;finish_reason=None
                    for line in response:
                        total+=len(line)
                        if total>8*1024*1024 or (timeout is not None and time.monotonic()-started>timeout):
                            raise ValueError('Completion stream limit')
                        if not line.startswith(b'data:'):continue
                        data=line[5:].strip()
                        if data==b'[DONE]':finished=True;break
                        if not data:continue
                        event=json.loads(data)
                        if event.get('usage'):usage=event['usage']
                        for choice in event.get('choices',[]):
                            if choice.get('finish_reason') is not None:finish_reason=choice['finish_reason']
                            text=choice.get('delta',{}).get('content')
                            if text:
                                if not isinstance(text,str):raise ValueError('Invalid stream content')
                                chunks.append(text);on_delta(text)
                    if not finished:raise ValueError('Incomplete stream')
                    return {'content':''.join(chunks),'model':model,'usage':usage,'finish_reason':finish_reason}
                raw = response.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ValueError("oversized completion")
            value = json.loads(raw)
            content = value["choices"][0]["message"]["content"]
            if not isinstance(content, str):
                raise ValueError("invalid content")
            return {"content": content, "model": model, "usage": value.get("usage") or {},
                    "finish_reason":value['choices'][0].get('finish_reason')}
        except error.HTTPError as exc:
            raise AgenticError("llm_http", f"Model endpoint returned HTTP {exc.code}") from None
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            raise AgenticError("llm_transport", "Model request failed or response was invalid") from None
