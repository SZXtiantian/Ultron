"""Wire contracts for the authenticated management channel."""
from agentic.sdk.contracts import obj
from agentic.sdk.schema import validate

TEXT = {'type': 'string', 'minLength': 1, 'maxLength': 64000}
KEY = {'type': 'string', 'pattern': '[A-Za-z0-9_-]{1,64}'}
ID = {'type': 'string', 'pattern': '[a-f0-9]{32}'}
COUNT = {'type': 'integer', 'minimum': 0, 'maximum': 2147483647}
CRITERIA = {'type': 'array', 'items': TEXT, 'minItems': 1, 'maxItems': 32}
SDK_CHECK = {'oneOf':[obj({'kind':{'enum':['photo','visual','unknown']}},('kind',)),
                      obj({'kind':{'const':'translation'},'delta_m':{'type':'array','minItems':3,'maxItems':3,
                          'items':{'type':'number'}}},('kind','delta_m'))]}
SDK_CHECKS = {'type':'array','minItems':1,'maxItems':32,
              'items':{'type':'array','minItems':1,'maxItems':16,'items':SDK_CHECK}}
LIMITS = dict(seconds=1800, revisions=None, recoveries=None, model_calls=None, tokens=2_000_000, attempts=None)
BUDGET = obj({key: COUNT if value is not None else {"oneOf": [COUNT, {"type": "null"}]} for key, value in LIMITS.items()})
FIELDS = {'acb_id': ID, 'conversation_id': KEY}
REQUESTS = {
    'acb_create': obj({'goal': TEXT, 'conversation_id': KEY, 'request_id': KEY,
                       'acceptance_criteria': CRITERIA, 'sdk_checks':SDK_CHECKS, 'budget': BUDGET,
                       'conversation_epoch': TEXT,'replace':ID}, ('goal',)),
    'acb_list': obj({'conversation_id': KEY}),
    'acb_update': obj({**FIELDS, 'revision': COUNT, 'patch': obj({'acceptance_criteria': CRITERIA,'current_goal':TEXT,'goal_constraints':{'type':'array','items':TEXT}})},
                      ('acb_id', 'revision', 'patch')),
    'acb_experience_search': obj({**FIELDS,'query':{'type':'string','maxLength':2048}},('acb_id','query')),
    'acb_snapshot': obj(FIELDS,('acb_id',)),
    'acb_operations': obj(FIELDS,('acb_id',)),
    'acb_approve': obj({**FIELDS,'operation_id':ID,'allow':{'type':'boolean'}},('acb_id','operation_id','allow')),
    'acb_events': obj({**FIELDS, 'cursor': COUNT, 'limit': {'type':'integer','minimum':1,'maximum':200}}, ('acb_id',)),
    'sub_acb_read': obj({'sub_acb_id': ID, 'conversation_id': KEY, 'summary':{'type':'boolean'}}, ('sub_acb_id',)),
    'sub_acb_list': obj({'parent_acb_id': ID, 'conversation_id': KEY}, ('parent_acb_id',)),
}
REQUESTS['acb_route']=REQUESTS['acb_create']
REQUESTS['acb_read']=obj({**FIELDS,'summary':{'type':'boolean'}},('acb_id',))
for method in ('acb_pause','acb_resume','acb_cancel','acb_export','acb_candidate'):
    REQUESTS[method] = obj(FIELDS, ('acb_id',))

def arguments(method, payload):
    return validate(payload, REQUESTS[method])

TERMINAL = {'SUCCEEDED', 'FAILED', 'CANCELLED'}
DORMANT = TERMINAL | {'PAUSED', 'WAITING_HUMAN','WAITING_EVENT'}
