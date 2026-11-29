"""Persist operation lifecycle facts; no scheduling or hardware control."""
import json
import time
class EventLog:
    def __init__(self,path=None):self.path=path
    def record(self,op):
        if self.path:
            with self.path.open('a',encoding='utf-8') as stream:
                stream.write(json.dumps({'id':op.id,'task_id':op.task_id,'capability':op.capability,
                    'state':op.state,'time':time.time(),
                    'approval_decision':(op.approval or {}).get('decision')},ensure_ascii=False)+'\n')
