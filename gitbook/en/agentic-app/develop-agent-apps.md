# Developing Apps

## Layout and entry point

Apps use a flat directory. IDs start with a lowercase letter, followed by lowercase letters, digits or underscores, up to 64 characters. The loader rejects symlinks, escaped paths and nested App calls.

```text
apps/
└── read_host/
    ├── app.toml
    └── main.py
skills/app/
└── read_host/
    └── SKILL.md
```

`app.toml`:

```toml
id = "read_host"
description = "Read Kernel host information; does not control hardware."
parameters = []
```

`main.py`:

```python
async def run(sdk):
    info = await sdk.system.info()
    return {"platform": info.platform, "machine": info.machine}
```

Call it from a policy:

```python
async def main(sdk, apps):
    return await apps.run("read_host")
```

Arguments must match the required and optional manifest lists, without duplicates. `context` is reserved for execution-layer injection.

## AppContext

Add `context=None` when the App needs configuration or private state:

```python
async def run(sdk, context=None):
    settings = context.config()
    return {"settings": settings}
```

| Method | Purpose |
| --- | --- |
| `config()` | Load, merge and validate App settings as a dictionary |
| `save(key, value)` / `load(key)` | Write/read `var/data/apps/<id>/<key>.json`, with a 32-character hexadecimal key |
| `artifact(path)` | Check an existing file under deployment `var/data`, at most 16 MiB |

AppContext is a trusted execution helper, not a Kernel SDK method or model tool. Configuration is validated before App import; the App still checks business and cross-field conditions. Results must convert to finite JSON.

## Development boundaries

Trusted Apps may use loops and local sensing algorithms and are not restricted by the generated-policy AST subset. Access hardware through the SDK, not direct ROS commands. Do not treat model suggestions or cached targets as fresh feedback, and do not automatically retry failed motion. Add an App Skill and reopen the client. New built-in Apps also require packaging-resource and installer-manifest updates; there is no App package manager yet.
