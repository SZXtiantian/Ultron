"""Trusted compatibility transport for a configured loopback vision provider."""
import json
from urllib import request
from urllib.parse import urlsplit

from agentic.adapters.llm.images import provider_messages
from agentic.sdk.errors import AgenticError


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None


def complete(config,messages,max_tokens=None,*,verification=False):
    settings=config.vision
    url=settings.get('base_url','').rstrip('/')
    target=urlsplit(url)
    if (not settings.get('enabled') or target.scheme!='http' or target.hostname not in ('127.0.0.1','localhost','::1')
            or target.username or target.password or target.query or target.fragment):
        raise AgenticError('vision_config','Local vision needs a configured loopback endpoint')
    model=settings['model']
    body=dict(model=model,temperature=0,max_tokens=max_tokens or 1200,response_format={'type':'json_object'},
              messages=provider_messages(config.root,messages))
    req=request.Request(url+'/chat/completions',data=json.dumps(body).encode(),headers={'Content-Type':'application/json'})
    with request.build_opener(request.ProxyHandler({}),NoRedirect()).open(req,timeout=None if verification else config.llm_timeout) as stream:
        reply=json.loads(stream.read(1024*1024))
    choice=reply['choices'][0]
    return dict(content=choice['message']['content'],model=reply.get('model',model),
                usage=reply.get('usage') or {},finish_reason=choice.get('finish_reason'))

