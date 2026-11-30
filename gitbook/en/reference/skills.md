# SDK Skills and App Skills

A Skill is model-facing reference text with a `SKILL.md` entry point. It does not execute code, invoke or nest another Skill. Discovery is flat.

```text
skills/
├── sdk/
│   ├── core/SKILL.md
│   ├── robot/SKILL.md
│   ├── system/SKILL.md
│   └── llm/SKILL.md
└── app/
    ├── inspect_station/SKILL.md
    └── pick_block/SKILL.md
```

## Model injection

Each turn reads the capability catalog, App metadata and full text of both Skill categories into the model prompt. The model does not merely receive paths. Conversation mode also receives reference knowledge; task mode uses the active Kernel catalog to write policies.

| Knowledge | Purpose |
| --- | --- |
| Capabilities | Machine contracts: method, input/output schemas, effects, resources, deadlines and errors |
| App metadata | Installed executable Apps and their task arguments |
| SDK Skills | Units, frames, call rules, result semantics and composition |
| App Skills | Business capability, modes, parameters and limits |

There is no retrieval-based or nested Skill selection. Individual files are limited to 64 KiB and the aggregate has a separate character budget. Do not include model weights, logs or datasets. Knowing an image path does not expose its pixels; `llm.chat` does not automatically read images or the repository.

## Writing guidance

Put general rules in core and task examples under the relevant SDK method or App. State units, required inputs, effects and verification limits. Avoid global rules that hard-code a particular task's route or push business arguments into Kernel interfaces.
