"""Explicit single-episode entry. Reuse only benchmark setup, telemetry and collection."""
import argparse
import asyncio
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE=Path(__file__).resolve().parent
SRC=HERE.parents[2]
sys.path.insert(0,str(SRC))


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--minimal',action='store_true',help='Use the isolated LADDER execution experiment')
    p.add_argument('--run',action='store_true')
    p.add_argument('--run-id',type=int,choices=range(1,100),metavar='N',
                   help='Use a fresh numbered directory. Existing manifests are never replaced.')
    args=p.parse_args()
    base=Path(os.environ['ULTRON_HARNESS_BUILD']).resolve()
    runs=base.parent
    dst=base/('b05' if args.run_id is None else f'b05-{args.run_id}')
    dst.mkdir(mode=0o700,exist_ok=True)
    spec=importlib.util.spec_from_file_location('benchmark',HERE/'b05-ten.py')
    b=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b)
    b.HERE=dst
    b.BASE=runs/'plate-projection-1215'
    b.SECRET=b.BASE/'M/runtime/config/secrets.env'
    b.SRC=SRC
    b.CFG=runs/'remaining-goals-v40/gen2/runtime/config/agentic.toml'
    setup=b.prepare
    def prepare(folder,source,check=False):
        if source is not None:
            raise ValueError('FilePolicy disabled')
        k=setup(folder,None,check)
        if args.minimal:
            if k.config.robot['backend']!='ladder':
                raise ValueError('Simulation only')
            k.world.minimal_ladder=True
            # Reuse the baseline's RGB-D table estimate and urgency rule.
            def prioritize(order,book,current,first):
                initial=book['initial_views']
                tol=book['pose_resolution']
                if not hasattr(prioritize,'boundary'):
                    prioritize.boundary=b.table_boundary(k.world,initial,tol)
                margins={i:m for i in order if current[i] and
                         (m:=b.support_margin(current[i],prioritize.boundary,first=first)) is not None}
                return b.next_transfer(order,initial,current,tol,margins,first),margins
            k.acbs.prioritize=prioritize
        k.acbs.harness_defaults=dict(categories=sorted({o['category'] for o in b.scene['objects']}),
                                     expected_count=10)
        return k
    b.prepare=prepare
    with tempfile.TemporaryDirectory() as tmp:
        k=prepare(Path(tmp),None,True)
        from agentic.execution.acb.contracts import LIMITS
        if LIMITS['seconds']!=1800 or k.config.vision['grasp_seed']!=17:
            raise ValueError('configuration mismatch')
    manifest=dict(commit=subprocess.check_output(['git','-C',str(SRC),'rev-parse','HEAD'],text=True).strip(),
                  config_sha256=hashlib.sha256(b.CFG.read_bytes()).hexdigest(),task='all10_plate-v0',
                  layout=21,seed=21,grasp_seed=17,steps=1000,tokens=1000000,seconds=1800,
                  runtime='harness',apps=False,minimal=args.minimal)
    print(manifest,flush=True)
    if not args.run:
        return
    if subprocess.check_output(['git','-C',str(SRC),'status','--porcelain']):
        raise RuntimeError('source not frozen')
    with (runs/'mtlive/b05.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        free=subprocess.check_output(['nvidia-smi','--query-gpu=memory.free',
                                    '--format=csv,noheader,nounits'],text=True)
        if int(free)<=40960:
            raise RuntimeError('GPU not idle')
        with (dst/'manifest.json').open('x') as f:
            json.dump(manifest,f)
        folder=dst/'episode'
        folder.mkdir()
        asyncio.run(b.run(folder,None))


if __name__=='__main__':
    main()
