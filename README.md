<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://www.openlogix.org/brand/readme/core-dark.svg">
  <img alt="logix-core" src="https://www.openlogix.org/brand/readme/core-light.svg" height="96">
</picture>

<br>

[![License: MIT or Apache 2.0](https://img.shields.io/badge/License-MIT%20or%20Apache%202.0-blue)](#license)

<img src="https://www.openlogix.org/brand/readme/macos.svg" height="40" alt="macOS (Apple Silicon)" title="macOS (Apple Silicon)"> <img src="https://www.openlogix.org/brand/readme/windows.svg" height="40" alt="Windows (x64)" title="Windows (x64)"> <img src="https://www.openlogix.org/brand/readme/linux.svg" height="40" alt="Linux (x64)" title="Linux (x64)">

[![core-build](https://img.shields.io/github/actions/workflow/status/openlogix/logix-core/build-pre-release.yaml?branch=main&label=core-build)](https://github.com/openlogix/logix-core/actions/workflows/build-pre-release.yaml)
[![core-restarts](https://img.shields.io/github/actions/workflow/status/openlogix/logix-core/restart-lost-jobs.yaml?branch=main&label=core-restarts)](https://github.com/openlogix/logix-core/actions/workflows/restart-lost-jobs.yaml)

> [!IMPORTANT]
> **Use it through Logix Engine.** logix-core is meant only for [Logix Engine](https://www.openlogix.org/engine/), which downloads it and runs its tools. It isn't for use on its own, and its content and layout may change at any time. To use these tools, use Logix Engine or a frontend built on it, such as [Logix IDE](https://www.openlogix.org/ide/).

`logix-core` is the package of open source FPGA tools that Logix Engine
downloads: one `.tgz` per platform, published here as dated releases.
It isn't an Open Logix product and has no product page.

Inside each package, every tool is in a folder of its own. Each is its
upstream release, unchanged, except `wdi-simple/`, built here from its
upstream source, and `logix-viewer/`, Open Logix's own program:

| Folder | Upstream | Platforms |
| --- | --- | --- |
| `oss-cad-suite/` | [YosysHQ OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build): yosys, nextpnr, icestorm, Project Trellis, Apycula, Icarus Verilog, Verilator, openFPGALoader and more | macOS (Apple Silicon), Linux x64, Windows x64 |
| `openxc7/` | [openXC7](https://github.com/openXC7/distribution): nextpnr-xilinx and the Project X-Ray tools and database | macOS (Apple Silicon), Linux x64, Windows x64 |
| `verible/` | [CHIPS Alliance Verible](https://github.com/chipsalliance/verible): the Verilog formatter and language server | macOS (Apple Silicon), Linux x64, Windows x64 |
| `elkjs/` | [ELK for JavaScript](https://github.com/kieler/elkjs) (the Eclipse Layout Kernel), which lays out Logix Engine's design diagrams; the engine runs it itself | macOS (Apple Silicon), Linux x64, Windows x64 |
| `wdi-simple/` | [libwdi](https://github.com/pbatard/libwdi)'s `wdi-simple`, which installs the WinUSB driver some boards need on Windows; Logix Engine runs it. libwdi publishes no build of it, so it's built here from libwdi's source, unmodified | Windows x64 |
| `logix-viewer/` | Open Logix's own Logix Viewer (this repo's `apps/viewer/`), the windows Logix Engine shows its pages in, such as waveforms and diagrams | macOS (Apple Silicon), Linux x64, Windows x64 |

`logix-core.json`, at the package's top, lists each folder's upstream file,
version and SHA-256, how Logix Engine runs it, and the FPGAs the tools can
build, generated from their databases. The boards and FPGAs
are a separate package, built by [Logix Catalog](https://github.com/openlogix/logix-catalog).

**Problems or ideas?** Report them in [Logix Engine's issues](https://github.com/openlogix/logix-engine/issues/new/choose): this repo takes no issues. Security problems: report them privately, as [SECURITY.md](https://github.com/openlogix/.github/blob/main/SECURITY.md) says.

## Running the tools in a terminal

For diagnostics, such as reproducing a problem in yosys for its developers,
each package has scripts that set up a terminal to run its tools by name
(`yosys`, `nextpnr-ice40`, `nextpnr-xilinx`, `openFPGALoader`,
`verible-verilog-format` and the rest), with the folders and variables
Logix Engine gives them. They aren't for normal use or for scripts: those
use Logix Engine.

**macOS and Linux** (bash or zsh):

```sh
source /path/to/logix-core/logix-environment
```

**Windows, Command Prompt:**

```bat
C:\path\to\logix-core\logix-environment.bat
```

**Windows, PowerShell** (the first line lets this window run scripts):

```powershell
Set-ExecutionPolicy -Scope Process Bypass
. C:\path\to\logix-core\logix-environment.ps1
```

The prompt then starts with `(logix-core)`. `deactivate` turns it off; in
the Command Prompt, close the window. Logix Engine's `get_engine_info` says
where its logix-core folder is.

## How it's made

[`pins.json`](pins.json) pins each tool's upstream release; it changes only
by pull request. [`scripts/build.py`](scripts/build.py) downloads the pinned
files, unpacks each into its folder unchanged, writes `logix-core.json` and
the `logix-environment` scripts, and packs a reproducible `.tgz`, so the same pins always give the same SHA-256.
The [build workflow](.github/workflows/build-pre-release.yaml) runs it for
each platform and publishes the day's pre-release, on every change and daily. Old pre-releases are deleted by the shared policy: one stays while a remote config names it, or while it's among the 5 newest. [`docs/design.md`](docs/design.md)
has the reasons and the processes.

## Trying changes locally

To try changes to `pins.json` or `apps/viewer/` before opening a pull request,
prepare an unpacked local core with
[`scripts/build-dev.sh`](scripts/build-dev.sh) and test it through Logix Engine
or a frontend such as Logix IDE without publishing a pre-release.

`scripts/build-dev.sh` needs Python 3.12+, `gh` and Rust (for `apps/viewer/`).
It builds Logix Viewer out of the repo (and `wdi-simple` on Windows), reuses
cached upstream downloads in `~/.logix/core-dev/`, skips `.tgz` compression to
leave the unpacked folder ready at `~/.logix/core-dev/<platform>/logix-core`,
and prints its path on `stdout` (progress goes to `stderr`). Repeated runs
return immediately when nothing changed; pass `--work <folder>` to change the
cache folder or `--force` to rebuild and re-unpack.

**With Logix IDE** (from a [`logix-ide`](https://github.com/openlogix/logix-ide) clone):

```sh
scripts/run.sh --core-repo-dir /path/to/logix-core
```

Its other options (`--engine-repo-dir`, `--catalog-repo-dir`, `--examples-local`) add a local Logix Engine, `logix-catalog` and examples, each from its own clone's path; with all of them, nothing is downloaded.

**With Logix Engine** (from a [`logix-engine`](https://github.com/openlogix/logix-engine) clone, so its tests or MCP sessions use the local folder instead of downloading a `logix-core` release):

```sh
export LOGIX_DEV_ENGINE_CORE_FOLDER="$(/path/to/logix-core/scripts/build-dev.sh)"
scripts/test.sh
scripts/run-in-claude.sh
```

See [`docs/design.md`](docs/design.md) for the design details.

## License

The packaging (this repo's files) is licensed under [MIT](LICENSE-MIT) or the
[Apache License 2.0](LICENSE-APACHE), at your option. Each tool in a package
keeps its own upstream license, shipped in its folder. Part of
[Open Logix](https://www.openlogix.org/).
