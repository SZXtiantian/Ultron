"""Typed deferred calls and operation handles. No public string dispatch."""
from dataclasses import dataclass
from typing import Generic,TypeVar
import asyncio
from agentic.sdk.errors import AgenticError
from agentic.sdk.contracts import Contract
from agentic.sdk.types import Request,Result

T=TypeVar('T',bound=Result)

@dataclass(frozen=True)
class Method(Generic[T]):
    contract:Contract
    request_type:type[Request]
    result_type:type[T]

class Call(Generic[T]):
    def __init__(self,channel,method:Method[T],request:Request,timeout=None):
        if type(request) is not method.request_type:raise AgenticError('arguments','Request type does not match method')
        self._channel=channel;self._method=method
        self._params=method.contract.inputs(request.to_params())
        self._timeout=timeout;self._used=False
    def __await__(self):return self._execute().__await__()
    async def _execute(self):
        operation=await self._channel.submit(self)
        return await self._channel.wait(operation)

class Operation(Generic[T]):
    def __init__(self,channel,operation_id,method:Method[T]):
        self.id=operation_id;self._channel=channel;self._method=method
        self._result=None;self._complete=False

class Channel:
    def __init__(self,transport):self._transport=transport;self.source_node=None;self.app_call=None;self.scope=None
    async def submit(self,call:Call[T],*,after=(),timeout=None)->Operation[T]:
        if not isinstance(call,Call) or call._channel is not self:
            raise AgenticError('arguments','submit requires an SDK call from this SDK instance')
        if not isinstance(after,(list,tuple)) or any(not isinstance(op,Operation) or op._channel is not self for op in after):
            raise AgenticError('arguments','Dependencies must be operation handles from this SDK instance')
        if call._used:raise AgenticError('call_consumed','SDK call can only be submitted once')
        duration=timeout if timeout is not None else call._timeout
        # The existing verification operation inherits the ACB lifetime, including queued VLM work.
        if duration is None and call._method.contract.name!='evidence.verify':
            duration=call._method.contract.timeout(call._params)
        if duration is not None and (isinstance(duration,bool) or not isinstance(duration,(int,float)) or not 0<duration<=86400):
            raise AgenticError('arguments','Invalid operation timeout')
        call._used=True
        value=await self._transport.request('submit',capability=call._method.contract.name,
            params=call._params,after=[op.id for op in after],timeout=duration,source_node=self.source_node,app_call=self.app_call,scope=self.scope)
        return Operation(self,value['id'],call._method)
    async def wait(self,operation:Operation[T])->T:
        if not isinstance(operation,Operation) or operation._channel is not self:
            raise AgenticError('arguments','wait requires an operation handle from this SDK instance')
        if operation._complete:return operation._result
        while True:
            op=await self._transport.request('operation',id=operation.id)
            if op['state'] in ('succeeded','failed','timed_out','cancelled','blocked'):
                if op['state']!='succeeded':
                    error=op['error'] or {'code':op['state'],'message':'Operation did not succeed'}
                    raise AgenticError(error['code'],error['message'],error.get('details'))
                data=operation._method.contract.output(op['result'])
                operation._result=operation._method.result_type(**data);operation._complete=True
                return operation._result
            await asyncio.sleep(.02)
