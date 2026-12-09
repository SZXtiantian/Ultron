"""Persist operation lifecycle facts; no scheduling or hardware control."""
import json
import time
class EventLog:
    def __init__(self,path=None):self.path=path
    def record(self,op):
        if self.path:
            with self.path.open('a',encoding='utf-8') as stream:
                stream.write(json.dumps({'id':op.id,'task_id':op.task_id,'capability':op.capability,
                    'state':op.state,'time':time.time(),'queue':op.queue,'kind':op.kind,'owner':op.owner,'waiting_reason':op.waiting_reason,
                    'ready_at':op.ready_at,'queue_wait_s':op.queue_wait_s,
                    'resource_claims':op.resource_claims,'uncertain_resources':op.uncertain_resources,
                    'approval_decision':(op.approval or {}).get('decision')},ensure_ascii=False)+'\n')
