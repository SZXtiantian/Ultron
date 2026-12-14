"""Parent control over the existing model broker and Kernel task record."""
import asyncio
import json
from agentic.config import private_write
from agentic.execution.apps import Apps, skills
from agentic.execution.planner import parent_messages
from agentic.sdk.errors import AgenticError
from .scene import NativeScene, photo_message


class KernelAdapter:
    def __init__(self,kernel):
        self.kernel=kernel
        self.root=kernel.config.root
        settings=getattr(kernel.config,'vision',{})
        self.scene=NativeScene(kernel,settings,self.plan)

    def catalogs(self):
        apps=self.kernel.discovery.refresh()
        return self.kernel.catalog.describe(),apps

    def prompt(self,row):
        caps,apps=self.catalogs()
        facts=dict(goal=row['original_goal'],acceptance_criteria=row['acceptance_criteria'],
                   verified=list(row['verified_progress']),remaining_bindings=row.get('remaining_bindings'),
                   evidence=row['verified_progress'],last_execution=row.get('last_execution'),last_observation=row.get('last_observation'),
                   apps=apps,capabilities=caps,skills=skills(self.root))
        if row.get('planning_scene'):
            scene=row['planning_scene']
            facts['current_scene']={key:scene[key] for key in ('sensor_task','model','photo','pose','gripper','landmarks')}
        messages = parent_messages(facts)
        if self.scene.enabled and self.scene.provider == 'llm' and 'current_scene' in facts:
            messages[-1] = photo_message(messages[-1]['content'], facts['current_scene']['photo'])
        return messages

    async def plan(self,row,messages,max_tokens):
        models=self.kernel.models
        owner=self.kernel.acbs.agent.owner(row,call='scene-plan') if row.get('agent_epoch') else None
        key=models.start(messages,row['conversation_id'],False,self.kernel.config.llm.get('json_mode',True),
                         'planning',max_tokens=max_tokens,owner=owner)['id']
        try:
            while True:
                snapshot=models.get(key)
                if snapshot['state']=='succeeded':
                    return snapshot['result']
                if snapshot['state'] not in ('queued','running'):
                    raise AgenticError(**(snapshot['error'] or dict(code='model',message='Planning stopped')))
                await asyncio.sleep(.05)
        finally:
            models.cancel(key)

    def lookup(self,row,request):
        path=self.root/'var/data/submissions'/row['conversation_id']/(request+'.json')
        if path.is_file():
            return json.loads(path.read_text())['id']

    def submit(self,row,child,source,inspect=False):
        request=child['observation_request_id'] if inspect else child['sub_acb_id']
        private_write(self.root/'var/data/acb/managed'/row['conversation_id']/request,'observe' if inspect else 'policy')
        return self.kernel.tasks.submit(source,conversation_id=row['conversation_id'],request_id=request,
                                        request=row['original_goal'],replace=row.get('replace_kernel_task')
                                        if not inspect and child.get('policy_revision')==1 else None)['id']

    def report(self,key):
        return self.kernel.tasks.report(key)

    def cancel(self,key):
        return self.kernel.tasks.cancel(key)

    def quarantine(self):
        return bool(self.kernel.scheduler.resources.quarantined)
