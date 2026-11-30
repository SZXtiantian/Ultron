# Testing Apps

## Configuration and simulation

Run from the repository root:

```bash
python -m unittest discover -s tests -v
python deploy/generate_sdk.py --check
npm ci --ignore-scripts --prefix client
npm test --prefix client
```

Python tests cover configuration merging, types/bounds, unknown fields, manifests, model-catalog isolation, non-executing inspection and simulated picking plans. Client tests cover context, planning output and interaction logic. These are not hardware acceptance tests.

## Validation stages

| Stage | Checks | Does not prove |
| --- | --- | --- |
| Static/configuration | Manifests, schemas, policy syntax, generated SDK consistency | Device availability |
| Mock | Calls, scheduling, business composition and result shapes | Real geometry or feedback |
| Real read-only | Nodes, camera, clouds, joints, model and calibration | Safe motion paths |
| Real motion | Explicitly authorized staged acceptance with a clear workspace | Cannot be replaced by mock success |

Use an isolated deployment root with mock backend and motion disabled. Planning tests must check no motion capability was submitted. CLI `--plan-only` does not run an App and cannot replace App simulation tests.
