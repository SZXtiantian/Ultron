import json,sys,sqlite3,math,collections
from pathlib import Path
case=Path(sys.argv[1]); out=Path(sys.argv[2]); c=json.loads((case/'completed.json').read_bytes()); ep=Path(c['episode'])
t=json.loads(next(case.glob('runs/evaluations/*/trace.json')).read_bytes());o=t['operations'];a=t['acb']
db=sqlite3.connect(case/'runtime/var/data/acb/control.sqlite3')
def ev(k):return [json.loads(v) for v, in db.execute("select payload from events where kind=? order by seq",(k,))]
ledger=[json.loads(l) for l in (ep/'device.jsonl').read_text().splitlines()]
tcp=[json.loads(l) for l in (ep/'tcp.jsonl').read_text().splitlines()] if (ep/'tcp.jsonl').exists() else []
pts=[];strokes=[];rot=0;travel=0
for m in tcp:
 s=m['samples'];pts.extend(s)
 travel+=sum(math.dist(x['position_m'],y['position_m']) for x,y in zip(s,s[1:]))
 rot+=sum(2*math.acos(min(1,abs(sum(i*j for i,j in zip(x['orientation_xyzw'],y['orientation_xyzw']))))) for x,y in zip(s,s[1:]))
 if s:strokes.append(dict(start=s[0]['step'],end=s[-1]['step'],z0=s[0]['position_m'][2],z1=s[-1]['position_m'][2]))
api=[];fb=[];checks=[];cmds=[];bad=[];plans=[];term=[]
for i,p in enumerate(o):
 v=p.get('result');v=v if isinstance(v,dict) else {};cap=p['capability'];par=p.get('params') or {}
 if cap=='llm.chat':api.append(dict(operation=p['id'],usage=v.get('usage'),state=p['state']))
 if v.get('effect') and cap=='evidence.verify':
  checks.append(dict(id=p['id'],target=v.get('target'),effect=v['effect'],verdict=v.get('status'),reason=v.get('reason'),step=v.get('step'),sources=v.get('source_operation_ids')))
 if cap.startswith('robot.') and p['kind']=='command':cmds.append(dict(id=p['id'],kind=cap,status=p['state'],step=v.get('step'),steps=v.get('steps_used'),target_reached=v.get('target_reached'),error=p.get('error'),opening=v.get('target_opening')))
 if p['state']=='failed' or v.get('reason') in ('scene_changed_since_observation','ambiguous_object_track','object_track_unresolved'):bad.append(dict(id=p['id'],capability=cap,reason=v.get('reason') or p.get('error')))
 if cap=='grasp.plan':
  plan=v.get('operation_plan') or {};r=v.get('recovery_operation') or par.get('recovery_from')
  plans.append(dict(id=p['id'],status=v.get('status'),reason=v.get('reason'),recover=r,observation=par.get('before'),candidate=plan.get('candidate_id'),check=plan.get('trajectory_check'),cost=plan.get('estimated_steps')))
  if r:fb.append(dict(id=p['id'],event=r,status=v.get('status'),reason=v.get('reason'),distinct_candidates=[(q.get('candidate_id'),q.get('position_m')) for q in v.get('candidates',[])],tip=(plan.get('contact') or {}).get('position_m')))
 if cap=='evidence.terminal_frame' or (cap=='evidence.verify' and not v.get('effect')):term.append(dict(id=p['id'],name=cap,status=v.get('status'),reason=v.get('reason'),source=v.get('source_operation_id'),artifact=v.get('artifact_id')))
stats=dict(official=c['official'],acb=a['status'],error=a.get('error'),wall=c['agent_wall_s'],official_steps=c.get('official_steps'),last_receipt=max((r['after'] for r in ledger),default=0),max_z=max((p['position_m'][2] for p in pts),default=None),sampled_m=travel,sampled_rad=rot,strokes=strokes,checks=checks,commands=cmds,explicit=fb,plans=plans,terminal=term,failures=bad,
budget=a['budget'],spent=a['spent'],reservations=a['model_reservations'],models=api,compressions=ev('context.compacted'),graph_revisions=[{k:v.get(k) for k in ('completed_reused','ready_reused','retained_from')} for v in ev('graph.committed')])
recovery=[]
for i,p in enumerate(o):
 v=p.get('result') or {}
 if p['capability']!='grasp.plan' or not isinstance(v,dict) or not v.get('recovery_operation'):continue
 candidates=v.get('candidates',[]); chosen=(v.get('operation_plan') or {}).get('candidate_id')
 receipt=v['recovery_operation']; history=v.get('excluded_from_previous_attempts') or []
 audit=v.get('audit_ref')
 if audit:
  store=(case/'runtime/var/data/photos').resolve()
  audit_path=(store/audit).resolve()
  if store in audit_path.parents and audit_path.is_file():
   history=json.loads(audit_path.read_bytes()).get('excluded_from_previous_attempts',history)
 prior=next((x for x in history if x.get('operation_id')==receipt),{})
 following=[]
 for cmd in o[i+1:]:
  if cmd['capability']=='grasp.plan' and (cmd.get('result') or {}).get('status')=='PASS':break
  following.append(cmd)
 match=None
 for j,r in enumerate(following):
  mv=r.get('result') or {}
  if r['capability']!='robot.move_tip' or not mv.get('target_reached'):continue
  pos=mv.get('target_position_m')
  quat=mv.get('orientation_xyzw')
  cc=next((c for c in candidates if pos and math.dist(pos,c['position_m'])<.0005 and
      (not c.get('orientation_xyzw') or (quat and abs(sum(a*b for a,b in zip(quat,c['orientation_xyzw'])))>math.cos(.1)))),None)
  if cc is None:continue
  grip=next((x for x in following[j+1:] if x['capability']=='robot.set_gripper' and (x.get('result') or {}).get('target_opening')==0),None)
  if not grip:continue
  effect=next((x for x in following[j+1:] if x['capability']=='evidence.verify' and (x.get('result') or {}).get('effect')=='payload_held' and grip['id'] in (x['result'].get('source_operation_ids') or []) and x['result'].get('status') in ('PASS','FAIL')),None)
  until=effect['finished_at'] if effect else grip['finished_at']
  match=dict(candidate=cc.get('candidate_id'),contact_operation=r['id'],close_operation=grip['id'],
             displacement_mm=1000*math.dist(prior['position_m'],pos) if prior.get('position_m') else None,
             effect_operation=effect['id'] if effect else None,verdict=effect['result']['status'] if effect else None,
             acknowledged_steps=sum((x.get('result') or {}).get('steps_used',0) for x in following if x['kind']=='command' and x.get('finished_at') and x['finished_at']<=until))
  break
 recovery.append(dict(plan=p['id'],failed=receipt,frame=(p.get('params') or {}).get('before'),chosen=chosen,matched_prior_contact=bool(prior),prior_candidate=prior.get('candidate_id'),executed=match))
stats['recovery_chains']=recovery
meta=next(ep.glob('rec/*/episode_meta.yaml'),None)
stats['official_steps']=next((int(l.split(':')[1]) for l in meta.read_text().splitlines() if l.startswith('num_steps:')),None) if meta else None
stats['model_totals']={k:sum((x['usage'] or {}).get(k,0) for x in api) for k in ('prompt_tokens','completion_tokens','total_tokens')}
stats['ledger_total']=sum(v.get('tokens',0) for v in stats['reservations'].values() if v['state']=='settled')
stats['unsettled']=[k for k,v in stats['reservations'].items() if v['state']!='settled']

active_steps=0;held=[];closed=None;released=None;verified_intervals=[];first_held={}
for p in sorted(o,key=lambda x:x.get('finished_at') or float('inf')):
 v=p.get('result') or {};cap=p['capability']
 if not isinstance(v,dict):continue
 if p['kind']=='command':active_steps+=v.get('steps_used',0)
 if cap=='robot.set_gripper' and v.get('command_completed'):
  if v.get('target_opening')==0:closed=p['id'];released=None
  elif v.get('target_opening')==1 and closed:released=p['id']
 if cap!='evidence.verify':continue
 if v.get('effect')=='payload_held' and closed and closed in (v.get('source_operation_ids') or []):
  if v.get('status')=='PASS':held.append(closed)
  if v.get('status') in ('PASS','FAIL') and closed not in first_held:first_held[closed]=v['status']
 if v.get('effect')=='supported_by' and v.get('status')=='PASS' and released and closed in held and released in (v.get('source_operation_ids') or []):
  verified_intervals.append(dict(through=p['id'],target=v.get('target'),close=closed,release=released,steps_since_previous_verified_release=active_steps))
  active_steps=0;released=None;closed=None
stats['verified_release_intervals']=verified_intervals
stats['grip_verdict_by_closure']=first_held

out.write_text(json.dumps(stats,indent=2))
