# Configuration and environment variables

## Main file

`config/agentic.toml` under the deployment root is the active configuration. Source file `config/agentic.example.toml` is a complete example, not an automatically loaded user file.

| Section | Main fields | Purpose |
| --- | --- | --- |
| `client` | `default_mode`, `context_chars` | Initial mode and history character budget; default 24000, not a token limit |
| `kernel` | `port`, `call_timeout`, `task_timeout` | Local port, fallback call deadline and total task deadline |
| `robot` | `backend`, `allow_motion`, `require_motion_confirmation` | mock/ros selection, motion admission and per-operation confirmation |
| `llm` | `base_url`, `model`, `api_key_env`, `json_mode`, `timeout` | Model endpoint settings |
| `ros` | `setup`, `python`, `domain_id`, `rmw`, `rgb_topic` | Explicit ROS environment and RGB topic |
| `ros.robot` | `enabled`, `cloud_topic`, `base_frame`, `workspace`, `joint_pulse_limits`, etc. | Vendor control adapter, calibration and hardware limits |

Built-in SDK operations normally use their individual contract deadlines rather than `kernel.call_timeout`. `system.sleep` defaults to `seconds+5`, still bounded by the overall task deadline.

## Model credentials

```toml
[llm]
base_url = "https://api.example.com/v1"
model = "your-model-id"
api_key_env = "AGENTIC_LLM_API_KEY"
json_mode = true
timeout = 60
```

Use a Chat Completions-compatible endpoint. Natural-language replies stream; planning requests JSON object output when supported, followed by response and policy validation.

Credentials are read first from the environment variable named by `api_key_env`, then from a matching entry in `config/secrets.env`:

```text
AGENTIC_LLM_API_KEY=your-private-key
```

This is a simple `NAME=value` file, not a shell script. Do not use `export` or rely on shell quote expansion. Never commit credentials. After changes, reopen the client and restart an idle Kernel so both read the same configuration.

## Selecting a root

CLI `--root PATH` takes precedence over `AGENTIC_HOME`. An installed virtual environment can recognize its parent deployment; other source runs default to `.runtime`. The `bin/agentic` launcher binds its own root and is the recommended entry point.

See [App manifests](../agentic-app/app-manifest.md) for App defaults and overrides. `var/install.json` records installation metadata; it is not user configuration.
