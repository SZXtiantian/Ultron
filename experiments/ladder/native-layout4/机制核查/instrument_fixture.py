import sys
from pathlib import Path
root=Path(sys.argv[1])
import shutil
# Test fixtures can expose a symlink to the live checkout. Materialize only the Python package.
link=root/"src"
if link.is_symlink():
    previous=link.resolve(strict=True)
    target=root/"private-source"
    package=target/"Ultron"/"agentic"
    shutil.copytree(previous/"Ultron"/"agentic",package,symlinks=False,ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(previous/"Ultron"/"deploy",target/"Ultron"/"deploy",symlinks=False,ignore=shutil.ignore_patterns("__pycache__"))
    link.unlink()
    link.symlink_to(target,target_is_directory=True)
p=root/"src/Ultron/agentic/adapters/instance_tracking.py"
assert p.resolve(strict=True).is_relative_to(root.resolve(strict=True))
source=p.read_text()
needle="    folder=store/source['observation_id']"
extra='''    diagnostic_prior = store/"diagnostic-prior.json"
    if diagnostic_prior.is_file():
        priors=json.loads(diagnostic_prior.read_bytes())
        center=priors.get(current_stamp.get("artifact_id"),{}).get(source["instance_id"])
        if center is not None:
            source=dict(source,center_m=center)
'''
assert source.count(needle)==1
p.write_text(source.replace(needle,extra+needle))
