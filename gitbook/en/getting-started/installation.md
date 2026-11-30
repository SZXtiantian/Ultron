# Installation

## Requirements

- Python 3.10 or later; the real ROS backend requires Linux.
- Access to Python/npm registries and `nodejs.org` during installation.
- An empty deployment directory; the installer will not overwrite an existing installation.

Run from the source checkout:

```bash
python deploy/install.py --root "$HOME/agentic_os"
"$HOME/agentic_os/bin/agentic" call system.info
```

The installer creates a virtual environment, installs the Python package, downloads and verifies pinned Node 24.16.0 and builds the TypeScript client. The deployed client uses its own Node runtime. Windows installations use `bin/agentic.cmd`; the real ROS backend is unavailable on Windows.

## Result

Code, configuration and data live under one [deployment root](../reference/layout.md). The initial `mock` backend needs no ROS installation or robot. Model access requires [configuration](environment-variables.md).

The installer does not edit PATH, shell startup files or systemd, and does not start vendor ROS services. Use the full launcher path or add it to PATH yourself:

```bash
export PATH="$HOME/agentic_os/bin:$PATH"
agentic
```

No manual virtual-environment activation is necessary. Add the PATH setting to your shell configuration if persistence is desired.

## Additional options

```bash
python deploy/install.py --help
```

`--wheel` selects a prebuilt Python wheel; `--node-archive` selects a downloaded official Node archive, whose checksum is still verified. A complete client installation still needs npm dependencies. The installer currently supports fresh installations, not in-place upgrades or package-manager distribution.
