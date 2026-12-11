"""Contracts for trusted App receipts. Policies cannot submit a receipt."""
from agentic.sdk.schema import validate
from agentic.sdk.contracts import obj
from agentic.sdk.errors import AgenticError

LABEL = {'type':'string','minLength':1,'maxLength':1024}
LABELS = {'type':'array','items':LABEL,'maxItems':64}
BUDGET = obj({'max_duration_s':{'type':'number','exclusiveMinimum':0,'maximum':3600},
              'max_local_retries':{'type':'integer','minimum':0,'maximum':16}}, ('max_duration_s','max_local_retries'))
CONTRACT = obj({'mode':{'enum':['atomic','checkpointed']},'budget':BUDGET,
                'version':LABEL,'inspection_mode':LABEL,
                'preconditions':obj({'required':LABELS}), 'expected_effects':obj({'required':LABELS}),
                'local_adaptation':obj({'allowed':LABELS}), 'handoff':obj({'conditions':LABELS})},
               ('mode','budget','version'))
RESULT = obj({'status':{'enum':['completed','handoff_required','unknown']},'effect_verified':{'type':'boolean'},
              'criterion':LABEL,'evidence_refs':LABELS,'verifier':LABEL,'failure_type':LABEL,
              'local_adaptations':LABELS,'safe_to_retry':{'type':'boolean'},'progress':{'type':'object'},
              'handoff_required':{'type':'boolean'}}, ('status','effect_verified','criterion','evidence_refs','handoff_required'))

def receipt(result, manifest, params, source_node):
    result = validate(result, RESULT, code='execution_result')
    if result['effect_verified'] and (not result.get('verifier') or not result['evidence_refs'] or result['status']!='completed'):
        raise AgenticError('execution_result','Verified effects require a completed verifier with evidence')
    if result['handoff_required'] != (result['status']=='handoff_required'):
        raise AgenticError('execution_result','Inconsistent handoff result')
    return dict(app_id=manifest['id'],app_version=manifest['execution']['version'],params=params,
                source_node=source_node,result=result)


class AppHandoff(Exception):
    """End this managed policy at the first App handoff or unknown effect."""
