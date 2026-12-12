from pathlib import Path
import json,os,sys,subprocess,shutil,time
base,root,group=map(Path,sys.argv[1:4])
cases=[(sys.argv[4],int(sys.argv[5]))]
for rep in [int(sys.argv[6])]:
 for task,layout in cases:
  p=root/'cases'/group/(str(rep)+'-'+task+'-'+str(layout))
  if (p/'completed.json').exists():continue
  p.mkdir(parents=True,exist_ok=True)
  runtime=p/'runtime';runtime.mkdir(exist_ok=True)
  for name in ('start_device.py','ladder_device.py'):
   shutil.copy2(base/name,p/name)
  (p/'runs').mkdir(exist_ok=True)
  if not (p/'src').exists():(p/'src').symlink_to(base/'src')
  for name in ('bin','config','skills','apps'):
   shutil.copytree(base/'runtime'/name,runtime/name,dirs_exist_ok=True)
  for name in ('.venv','client','runtime'):
   if not (runtime/name).exists():(runtime/name).symlink_to((base/'runtime'/name).resolve())
  conf=runtime/'config/agentic.toml'
  key=group.name
  conf.write_text(conf.read_text().replace('grasp_backend = "geometry"', 'grasp_backend = "graspgenx"').replace('grasp_backend = "graspgenx"','grasp_backend = "'+('geometry' if key=='geometry' else 'graspgenx')+'"').replace('grasp_adaptation = "zero"','grasp_adaptation = "'+('zero' if key=='geometry' else 'learned')+'"').replace('[vision]','[vision]\ngrasp_seed = '+str(rep)))
  env=dict(os.environ,PYTHONPATH=str(base/'src/Ultron'))
  with (p/'case.log').open('a') as log:
   def run(args):return subprocess.run(list(map(str,args)),cwd=p,env=env,stdout=log,stderr=subprocess.STDOUT).returncode
   init=run([runtime/'.venv/bin/python','-c',"from pathlib import Path;from agentic.config import initialize;initialize(Path('runtime').resolve())"])
   started=run([runtime/'bin/agentic','kernel','start']) if not init else init
   try:
    rc=run(['/opt/conda/bin/python','-u',base/'src/Ultron/deploy/evaluate_ladder.py','--task',task,'--layout',layout,'--root',p]) if not started else started
   finally:run([runtime/'bin/agentic','kernel','stop'])
   summaries=list((p/'runs/evaluations').glob('*/evaluation.json'))
   if not summaries:raise RuntimeError(str(p)+' has no evaluation: rc '+str(rc))
   (p/'completed.json').write_text(summaries[0].read_text())
