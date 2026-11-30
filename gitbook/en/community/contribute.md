# Contributing

Choose the correct layer: SDK contracts, scheduling, domain services, adapters, Apps or client. Vendor dependencies belong in adapters, grasp logic in Apps and model knowledge in the relevant Skills.

## Checks

```bash
python deploy/generate_sdk.py --check
python -m unittest discover -s tests -v
npm ci --ignore-scripts --prefix client
npm test --prefix client
```

After changing `agentic/sdk/contracts.py`, run `python deploy/generate_sdk.py`. Update documentation, Skills and relevant tests; do not edit generated code without updating the contract.

Describe behavior, evidence and verification limits. Mock success is not hardware acceptance; real motion needs explicit operator authorization. Exclude credentials, models, datasets, virtual environments, node_modules, logs, runtime directories and personal maintenance records.

Chinese GitBook navigation is in `gitbook/SUMMARY.md`; English entry is `gitbook/en/README.md`. API pages use description, Parameters, Returns and Example sections. The repository uses Apache License 2.0; see the root LICENSE.
