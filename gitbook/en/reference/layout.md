# Repository and deployment layout

## Source

```text
Agentic_OS/
├── agentic/          Python SDK, Kernel, adapters, execution and CLI
├── client/           TypeScript conversation client and TUI
├── apps/             Built-in executable Apps
├── skills/           SDK and App Skills
├── config/           Public configuration example
├── deploy/           Installation, client build and SDK generation
├── tests/            App configuration and mock-workflow regression tests
├── gitbook/          Chinese/English documentation and assets
├── pyproject.toml    Python metadata, dependencies, entry points and resources
├── MANIFEST.in       Source-distribution resource rules
└── README.md         Project entry point
```

## Single-root deployment

```text
agentic_os/
├── bin/              Launchers bound to this root
├── .venv/            Python package and dependencies
├── runtime/node/     Pinned Node runtime
├── client/           Built terminal client and runtime dependencies
├── apps/             Executable Apps and manifests
├── skills/           Model-facing reference knowledge
├── config/
│   ├── agentic.toml
│   ├── secrets.env   Optional credential file
│   └── apps/         Optional App overrides
└── var/              Tasks, context, artifacts, logs, endpoint and install receipt
```

The installer creates this layout. Build caches and dependency trees do not belong in source control. It creates `var/install.json` as installation metadata; the runtime does not use it as SDK, App or ROS configuration. Preserve required var data separately before deleting an installation.
