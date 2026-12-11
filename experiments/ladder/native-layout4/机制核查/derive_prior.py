import json,sys
from history_probe import transport
sample=json.load(sys.stdin)
prior,reason=transport(sample["ops"],sample["source"],sample["stamp"])
if not prior:raise ValueError(reason)
print(json.dumps(prior))
