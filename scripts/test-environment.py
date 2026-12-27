#!/usr/bin/env python3
"""Tests a package's logix-environment scripts on the platform it's for.

    scripts/test-environment.py <unpacked logix-core>

In each shell the platform has: turns the environment on, checks that each
tool is the package's own and starts, turns it off and checks that nothing
is left. The package's folder must have no space in its path: the suite's own
gowin_pack can't run from one (upstream, OSS CAD Suite 2026-12-25).
"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TOOLS = [
    "yosys -V",
    "nextpnr-ice40 --version",
    "nextpnr-ecp5 --version",
    "nextpnr-himbaechel --version",
    "nextpnr-xilinx --version",
    "iverilog -V",
    "verilator_bin --version",
    "openFPGALoader --Version",
    "gowin_pack --help",
    "fasm2frames --help",
    "verible-verilog-format --version",
]
# A person's own settings: cleared while it's on, back when it's off.
OWN = {"PYTHONHOME": "/nowhere", "VERILATOR_ROOT": "/nowhere"}


def unix(script: Path) -> str:
    lines = [f'before="$(env | sort)"; PS1="mine "; . "{script}"; . "{script}"',
             'echo "PROMPT $PS1"; [ -z "${PYTHONHOME-}" ] || echo "BAD PYTHONHOME"']
    for tool in TOOLS:
        name = tool.split()[0]
        lines.append(f'echo "AT {name} $(command -v {name})"; {tool} >"$OUT" 2>&1 || {{ echo "BAD {tool}: $?"; cat "$OUT"; }}')
    lines += ['deactivate; echo "PROMPT $PS1"; unset PS1',
              '[ "$before" = "$(env | sort)" ] || { echo "BAD: something is left"; env | sort; }',
              'set | grep -i "^_logix" && echo "BAD: a variable is left"',
              'command -v deactivate && echo "BAD: deactivate is left"', "echo END"]
    return "\n".join(lines)


def powershell(script: Path) -> str:
    lines = ["$before = (Get-ChildItem env: | Out-String)", f'. "{script}"', f'. "{script}"',
             'Write-Output "PROMPT $(prompt)"',
             'if ($env:PYTHONHOME) { Write-Output "BAD PYTHONHOME" }']
    for tool in TOOLS:
        name = tool.split()[0]
        lines.append(f'Write-Output "AT {name} $((Get-Command {name}).Source)"')
        lines.append(f'cmd /c "{tool} >""%OUT%"" 2>&1"; if ($LASTEXITCODE) {{ Write-Output "BAD {tool}: $LASTEXITCODE"; Get-Content $env:OUT }}')
    lines += ["deactivate", 'Write-Output "PROMPT $(prompt)"',
              'if ($before -ne (Get-ChildItem env: | Out-String)) { Write-Output "BAD: something is left"; Write-Output $before; Get-ChildItem env: | Out-String }',
              'if (Get-Command deactivate -ErrorAction SilentlyContinue) { Write-Output "BAD: deactivate is left" }',
              "Write-Output END"]
    return "\r\n".join(lines)


def batch(script: Path) -> str:
    lines = ["@echo off", f'call "{script}"', "set once=%PATH%", f'call "{script}"',
             'if not "%once%"=="%PATH%" echo BAD: running it twice changes PATH',
             "echo PROMPT %PROMPT%", "if defined PYTHONHOME echo BAD PYTHONHOME"]
    for tool in TOOLS:
        name = tool.split()[0]
        lines.append(f'for %%i in ({name}.exe {name}.cmd) do if not "%%~$PATH:i"=="" echo AT {name} %%~$PATH:i')
        lines.append(f'call {tool} >"%OUT%" 2>&1 || (echo BAD {tool} & type "%OUT%")')
    return "\r\n".join([*lines, "echo END"])


def main() -> None:
    core = Path(sys.argv[1]).resolve()
    if os.name == "nt":
        shells = [("cmd", ["cmd", "/d", "/c"], batch, ".bat")]
        run = ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]
        shells += [(s, [s, *run], powershell, ".ps1") for s in ("powershell", "pwsh")]
    else:
        shells = [("bash", ["bash", "--noprofile", "--norc"], unix, ""), ("zsh", ["zsh", "-f"], unix, "")]
        # Everything a strict script may turn on.
        shells.append(("bash strict", ["bash", "-eu"], lambda s: f'. "{s}"\nyosys -V\ndeactivate\necho END', ""))
    failed = False
    for name, command, script, extension in shells:
        if not shutil.which(command[0]):
            print(f"== {name}: not on this computer")
            failed |= "CI" in os.environ
            continue
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / f"test{extension}"
            file.write_bytes((script(core / f"logix-environment{extension}") + "\n").encode())
            env = {**os.environ, **OWN, "OUT": str(Path(folder) / "out.txt")}
            done = subprocess.run([*command, str(file)], env=env, text=True, errors="replace",
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        print(f"== {name}\n{done.stdout}", flush=True)
        lines = done.stdout.splitlines()
        at = [line.split(" ", 2) for line in lines if line.startswith("AT ")]
        inside = [a for a in at if len(a) == 3 and Path(a[2]).resolve().is_relative_to(core)]
        prompts = sum(line.startswith("PROMPT (logix-core) ") for line in lines)
        strict = name == "bash strict"
        ok = done.returncode == 0 and lines and lines[-1].strip() == "END" and "BAD" not in done.stdout
        ok = ok and (strict or (len(inside) == len(at) == len(TOOLS) and prompts == 1))
        print("passed" if ok else f"FAILED (exit {done.returncode}, {len(inside)} of {len(TOOLS)} tools)", flush=True)
        failed |= not ok
    # Run instead of sourced: it says what to do.
    if os.name != "nt":
        done = subprocess.run(["bash", core / "logix-environment"], text=True, capture_output=True)
        failed |= done.returncode != 1 or "source" not in done.stderr
        print("run instead of sourced:", done.stderr.strip())
    sys.exit("FAILED" if failed else 0)


if __name__ == "__main__":
    main()
