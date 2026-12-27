"""Writes logix-core's logix-environment scripts (docs/design.md, The
environment scripts): they set up a terminal to run the package's tools by
name, for diagnostics, with the folders and variables of logix-core.json,
which Logix Engine reads too. build.py calls write().
"""

from pathlib import Path

# A person's own values of these change what the tools do. The engine passes
# none of a person's variables to a tool; these scripts clear only these.
CLEARED = ("PYTHONHOME", "PYTHONPATH", "VERILATOR_ROOT")
CLEARED_UNIX = (*CLEARED, "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH")

ABOUT = (
    "Sets up this terminal to run logix-core's FPGA tools by name, such as",
    "yosys, as Logix Engine runs them. For diagnostics only: logix-core is",
    "meant for Logix Engine, and its content may change at any time.",
)

UNIX = r"""# @ABOUT@
#
# In bash or zsh:  source <this file>     To undo it:  deactivate

# This file, in zsh and in bash.
if [ -n "${ZSH_VERSION-}" ]; then
    eval '_logix_file="${(%):-%x}"'
else
    _logix_file="${BASH_SOURCE-}"
    if [ "$_logix_file" = "$0" ]; then
        echo "Source this file instead of running it: source $0" >&2
        exit 1
    fi
fi

# Sourced again: undo the first time.
if [ -n "${_logix_core-}" ]; then
    deactivate
fi

_logix_core="$(cd "$(dirname "$_logix_file")" && pwd -P)"
unset _logix_file

# Sets a variable, or unsets it with no value given, keeping the old one.
_logix_set() {
    eval "_logix_had_$1=\${$1+yes} _logix_old_$1=\${$1-}"
    if [ $# -gt 1 ]; then
        export "$1=$2"
    else
        unset "$1"
    fi
}

deactivate() {
    for _logix_name in @NAMES@; do
        if eval "[ -n \"\${_logix_had_$_logix_name}\" ]"; then
            eval "export $_logix_name=\"\$_logix_old_$_logix_name\""
        else
            unset "$_logix_name"
        fi
        unset "_logix_had_$_logix_name" "_logix_old_$_logix_name"
    done
    if [ -n "${_logix_old_prompt+yes}" ]; then
        PS1="$_logix_old_prompt"
        unset _logix_old_prompt
    fi
    unset _logix_core _logix_name
    unset -f deactivate _logix_set
    hash -r 2>/dev/null || true
}

@SET@
if [ -n "${PS1-}" ]; then
    _logix_old_prompt="$PS1"
    PS1="(logix-core) $PS1"
fi
hash -r 2>/dev/null || true
"""

BAT = r"""@echo off
rem @ABOUT@
rem
rem In the Command Prompt, run this file. To undo it, close the window.

rem Run again: start from the same place.
if defined _LOGIX_OLD_PATH goto again
set "_LOGIX_OLD_PATH=%PATH%"
if not defined PROMPT set "PROMPT=$P$G"
set "PROMPT=(logix-core) %PROMPT%"
:again
set "PATH=%_LOGIX_OLD_PATH%"
@SET@
"""

PS1 = r"""# @ABOUT@
#
# In PowerShell:  . <this file>     To undo it:  deactivate

# Run again: undo the first time.
if ($global:_LogixOld) { deactivate }

$global:_LogixOld = @{}
$global:_LogixOldPrompt = $function:prompt

function global:deactivate {
    foreach ($name in @($global:_LogixOld.Keys)) {
        # Not SetEnvironmentVariable with $null: PowerShell 7 then leaves an
        # empty variable.
        if ($null -eq $global:_LogixOld[$name]) {
            Remove-Item "env:$name" -ErrorAction SilentlyContinue
        } else {
            Set-Item "env:$name" $global:_LogixOld[$name]
        }
    }
    $function:global:prompt = $global:_LogixOldPrompt
    Remove-Variable -Scope Global _LogixOld, _LogixOldPrompt
    Remove-Item function:deactivate
}

foreach ($name in @NAMES@) {
    $global:_LogixOld[$name] = [Environment]::GetEnvironmentVariable($name)
}
@SET@

function global:prompt { "(logix-core) " + (& $global:_LogixOldPrompt) }
"""


def write(core: Path, meta: dict) -> None:
    """Writes the platform's scripts at the top of `core`, from `meta`, the
    content of logix-core.json."""
    windows = meta["platform"].startswith("windows")
    path, env = [], {}
    for component in meta["components"].values():
        path += [p for p in component["run"]["path"] if p not in path]
        for name, value in component["run"]["env"].items():
            if env.setdefault(name, value) != value:
                raise SystemExit(f"logix-environment: two components set {name} differently")
    check_one_owner(core, path)
    cleared = [v for v in (CLEARED if windows else CLEARED_UNIX) if v not in env]

    if not windows:
        lines = [f'_logix_set PATH "{":".join(f"$_logix_core/{p}" for p in path)}:$PATH"']
        lines += [f'_logix_set {name} "$_logix_core/{value}"' for name, value in env.items()]
        lines += [f"_logix_set {name}" for name in cleared]
        save(core / "logix-environment", UNIX, "\n# ", lines, " ".join(["PATH", *env, *cleared]), "\n")
        return

    def back(p: str) -> str:
        return p.replace("/", "\\")

    # %~dp0 is the file's folder and ends with a backslash.
    lines = [f'set "PATH={";".join(f"%~dp0{back(p)}" for p in path)};%PATH%"']
    lines += [f'set "{name}=%~dp0{back(value)}"' for name, value in env.items()]
    lines += [f'set "{name}="' for name in cleared]
    save(core / "logix-environment.bat", BAT, "\nrem ", lines, "", "\r\n")

    lines = [f'$env:PATH = "{";".join(f"$PSScriptRoot\\{back(p)}" for p in path)};$env:PATH"']
    lines += [f'$env:{name} = "$PSScriptRoot\\{back(value)}"' for name, value in env.items()]
    lines += [f"$env:{name} = $null" for name in cleared]
    names = ", ".join(f"'{n}'" for n in ["PATH", *env, *cleared])
    save(core / "logix-environment.ps1", PS1, "\n# ", lines, names, "\r\n")


def save(file: Path, text: str, about: str, lines: list, names: str, newline: str) -> None:
    text = text.replace("@ABOUT@", about.join(ABOUT))
    text = text.replace("@SET@", "\n".join(lines)).replace("@NAMES@", names)
    file.write_bytes(text.replace("\n", newline).encode("ascii"))


def check_one_owner(core: Path, path: list) -> None:
    """The scripts put every tool's folders on one PATH, while the engine
    gives each tool only its own. That's the same only as long as no file is
    in two of the folders, such as two versions of a program or a DLL."""
    owner = {}
    for folder in path:
        for file in (core / folder).iterdir():
            if file.is_dir():
                continue
            other = owner.setdefault(file.name.lower(), folder)
            if other != folder:
                raise SystemExit(f"logix-environment: {file.name} is in {other} and in {folder}: "
                                 "one PATH for every tool would run the wrong one")
