#!/usr/bin/env python3
"""Compares two sets of FPGA tools (docs/design.md, Evaluating a tool release).

    scripts/compare-tools.py --old <logix-core folder> --new <logix-core folder>
        --engine <folder with logix-engine> --examples <examples folder>
        [--catalog <logix-catalog folder>] [--filter <regex>] [--jobs 3]

Every example (<examples>/<board>/<name>/, Logix IDE's format) and every
regression design (compare/regressions/, the same format) is built by Logix
Engine with each set of tools. Then each of its testbenches runs once more
with the synthesized circuit next to the design: the circuit gets the
design's inputs, and its outputs must always equal the design's. That finds
a synthesis bug that builds without a word, such as wrong block RAM contents
(yosys#6598), and needs no change to the testbench.

Writes <work>/report-<old>-<new>.md and exits with 1 when something needs a
look. Results are kept in <work>/results and reused, so a second run does
only what changed. Runs on macOS and Linux, with Python 3.12+.
"""

import argparse
import collections
import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import threading
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from logix_engine import Engine, EngineError  # noqa: E402  (a copy of Logix Engine's sample client)

REPO = Path(__file__).resolve().parent.parent
MODELS = REPO / "compare" / "models.v"
# Raise it when this script's results change meaning, so none is reused.
VERSION = 4
# A circuit takes far longer to simulate than its design. A long run is cut
# here (seconds) and reported as such: what ran was compared.
CIRCUIT_SECONDS = 60
RAM_TYPE = re.compile(r"RAM|ROM|^DP|^SP|^SDP|^PDP")
CONSTRAINTS = (".pcf", ".lpf", ".cst", ".xdc")


def sha(*parts) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update((p if isinstance(p, bytes) else str(p).encode()) + b"\0")
    return h.hexdigest()


class Core:
    """An unpacked logix-core."""

    def __init__(self, folder: str):
        self.folder = Path(folder).expanduser().resolve()
        text = (self.folder / "logix-core.json").read_bytes()
        self.id = sha(text)[:16]
        parts = json.loads(text)["components"]
        self.name = parts["oss-cad-suite"]["source"]["release"]
        self.openxc7 = parts["openxc7"]["source"]["release"]


class Project:
    """A design in Logix IDE's format: one folder, its top module `main`."""

    def __init__(self, folder: Path, name: str, debug: bool = False):
        self.folder, self.debug = folder, debug
        self.name = name + (" (debug build)" if debug else "")
        self.settings = tomllib.loads((folder / "logix-ide.toml").read_text(encoding="utf-8"))
        files = sorted(p.name for p in folder.iterdir() if p.suffix in (".v", ".sv"))
        self.testbenches = [f for f in files if re.search(r"_tb\.s?v$", f)]
        self.sources = [f for f in files if f not in self.testbenches]
        self.constraint = next(p.name for p in sorted(folder.iterdir()) if p.suffix in CONSTRAINTS)
        self.hash = sha(*(x for p in sorted(folder.rglob("*")) if p.is_file()
                          for x in (p.relative_to(folder), p.read_bytes())), debug)

    def request(self, work: Path) -> dict:
        r = {"board": self.settings["board"], "source_folder": str(work),
             "source_files": self.sources, "defines": self.settings.get("macros", {})}
        if (work / "boards").is_dir():
            r["custom_boards_folder"] = str(work / "boards")
        return r


def find_projects(folder: Path, debug_builds: bool = True) -> list:
    out = []
    for toml in sorted(folder.glob("*/*/logix-ide.toml")):
        name = str(toml.parent.relative_to(folder))
        out.append(Project(toml.parent, name))
        if debug_builds and (toml.parent / "debug.toml").is_file():
            out.append(Project(toml.parent, name, debug=True))
    return out


# ---- One design with one set of tools ----


def normal(text: str, core: Core) -> str:
    """A tool's message without what differs from run to run."""
    text = text.replace(str(core.folder), "<core>")
    text = re.sub(r"\$[\w$:.\\/<>-]*\d[\w$:.\\/<>-]*", "$...", text)
    return re.sub(r"\s+", " ", text).strip()


def top_module(netlist: Path) -> dict:
    found = json.loads(netlist.read_text())["modules"]
    return next(m for m in found.values() if int(m["attributes"].get("top", "0"), 2))


def ram_contents(netlist: Path) -> list:
    """The netlist's RAMs that have contents: type, digest, unknown bits."""
    top = top_module(netlist)
    rams = []
    for cell in top["cells"].values():
        if not RAM_TYPE.search(cell["type"].lstrip("\\")):
            continue
        init = {k: str(v) for k, v in cell.get("parameters", {}).items() if k.startswith("INIT")}
        if any(set(v) - {"0", "x"} for v in init.values()):
            rams.append([cell["type"], sha(*sorted(init.items()))[:12],
                         sum(v.count("x") for v in init.values())])
    return sorted(rams)


def build(engine: Engine, core: Core, project: Project, work: Path) -> dict:
    s = project.settings
    request = {**project.request(work), "top_module": "main", "constraint_file": project.constraint,
               "build_folder": str(work / "_build"), "lint": True}
    if project.debug:
        request["debug_file"] = "debug.toml"
    elif s.get("clocks", {}).get("check"):
        request["check_clocks"] = True
        request["clocks"] = {
            name: {k: v for k, v in (("mhz", t.get("mhz")), ("margin_percent", t.get("margin")))
                   if v is not None}
            for name, t in s["clocks"].get("targets", {}).items()}
    if "dsp" in s.get("build", {}):
        request["use_dsp"] = s["build"]["dsp"]
    error = None
    try:
        r = engine.call("build", **request)
    except EngineError as e:
        r = (e.error.get("data") or {}).get("build")
        error = f"{e.category}: {normal(str(e), core)}"
        if not r:
            details = [d["text"] for d in e.error.get("diagnostics", []) if d["severity"] == "error"]
            return {"error": normal(" / ".join([error] + details[:3]), core)}
        # A build that fails only a check (its clocks) doesn't give its
        # commands: build it again without the check.
        if not any(c["tool"] == "yosys" for c in r.get("commands", [])):
            request.update(check_clocks=False, build_folder=str(work / "_build_unchecked"))
            r = {**r, "commands": engine.call("build", **request)["commands"]}
    netlist = work / "_build" / "hardware.json"
    return {
        "error": error,
        "warnings": sorted({f"{d['tool']}: {normal(d['text'], core)}" for d in r["diagnostics"]}),
        "resources": {x["kind"]: x["used"] for x in r["resources_summary"]},
        "clocks": {c["name"]: c["max_mhz"] for c in r["clocks_summary"]},
        "rams": ram_contents(netlist),
        "yosys": next(c for c in r["commands"] if c["tool"] == "yosys"),
    }


# ---- The synthesized circuit next to the design, in the testbench ----


class Skip(Exception):
    """Why a testbench can't check the circuit."""


def strip_comments(text: str) -> str:
    return re.sub(r"//[^\n]*|/\*.*?\*/", " ", text, flags=re.S)


def modules(text: str) -> dict:
    return {m[1]: m[2] for m in re.finditer(r"\bmodule\s+(\w+)(.*?)\bendmodule\b", text, re.S)}


def balanced(text: str, start: int) -> int:
    """The index after the parenthesis closing the one at `start`."""
    depth = 0
    for i in range(start, len(text)):
        depth += (text[i] == "(") - (text[i] == ")")
        if depth == 0:
            return i + 1
    raise Skip("its testbench can't be parsed")


def instances(testbench: str) -> list:
    """`main`'s instances in a testbench: their paths and parameters."""
    found = []
    for tb, body in modules(testbench).items():
        for m in re.finditer(r"\bmain\b", body):
            i, params = m.end(), []
            m2 = re.compile(r"\s*#\s*").match(body, i)
            if m2:
                end = balanced(body, m2.end())
                params = re.findall(r"\.(\w+)\s*\(", body[m2.end():end])
                i = end
            m3 = re.compile(r"\s*(\w+)\s*\(").match(body, i)
            if m3:
                found.append((tb, m3[1], params))
    return found


def run(args, cwd, path, timeout=900) -> str:
    env = {"PATH": path, "HOME": os.environ["HOME"], "TMPDIR": os.environ.get("TMPDIR", "/tmp")}
    try:
        p = subprocess.run(args, cwd=cwd, env=env, timeout=timeout, text=True, errors="replace",
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except subprocess.TimeoutExpired as e:
        return (e.stdout or b"").decode(errors="replace") + "\nCUT\n"
    if p.returncode != 0 and "SHADOW" not in p.stdout:
        raise RuntimeError(f"{Path(args[0]).name}: " + p.stdout.strip()[-600:])
    return p.stdout


def without_models(library: str) -> set:
    """The library's cells with no behavior: only ports and parameters."""
    # After the ports: behavior, or a cell inside, such as `MUX2 mux2_lut5 (`.
    return {name for name, body in modules(strip_comments(library)).items()
            if not re.search(r"\b(assign|always|initial|buf|not|and|or|xor)\b|^\s*[A-Z]\w*\s+(#|\w+\s*\()",
                             body.partition(";")[2], re.M)}


def shadow_verilog(tb: str, dut: str, index: int, ports: dict) -> str:
    """Drives circuit `index` with the inputs of `<tb>.<dut>` and compares
    their outputs. A difference shorter than 10 ps isn't one: the circuit's
    cells may settle in more steps than the design."""
    lines, pins = [], []
    for name, port in ports.items():
        width, there = len(port["bits"]), f"{tb}.{dut}.\\{name} "
        if port["direction"] != "output":
            pins.append(f".\\{name} ({there})")
            continue
        o = f"o{index}_{name}"
        pins.append(f".\\{name} ({o})")
        lines += [
            f"  wire [{width - 1}:0] {o};",
            f"  wire {o}_raw = (^{there} === 1'bx) ? 1'b0 : ({there} !== {o});",
            f"  wire #0.01 {o}_bad = {o}_raw;",
            f"  always @({there}) changes = changes + 1;",
            f"  always @(posedge {o}_bad) begin bad = bad + 1; if (bad <= 3) $display("
            f"\"SHADOW differs: {dut}.{name} is %b, the circuit's %b, at %0t\", {there}, {o}, $time); $fflush; end",
        ]
    return "\n".join(lines + [f"  logix_circuit_{index} c{index} ({', '.join(pins)});"])


def shadow(engine: Engine, core: Core, project: Project, yosys: dict, tb_file: str, work: Path,
           request: dict, memo) -> str:
    """Runs one testbench with the synthesized circuit next to the design."""
    tb_text = strip_comments((work / tb_file).read_text())
    found = instances(tb_text)
    if not found:
        raise Skip("its testbench tests a part of the design")
    sources = {f: strip_comments((work / f).read_text()) for f in project.sources}
    # A module with simulation-only code, such as a PLL, has no cell the
    # simulator can run: it stays out of the circuit, which uses the design's.
    outside = [m for text in sources.values() for m, body in modules(text).items()
               if m != "main" and "SYNTHESIZE" in body]
    path = re.search(r"\bPATH=(\S+)", yosys["shell"])[1]

    test = engine.call("test", **request, testbench_files=[tb_file],
                       build_folder=str(work / "_build_tb"), stop_at_first_failure=False)
    result = test["testbenches"][0]
    if not result["passed"]:
        return "the testbench itself fails: " + "; ".join(d["text"] for d in result["diagnostics"])[:300]
    iverilog = next(c["args"] for c in test["commands"] if c["tool"] == "iverilog")
    vvp = iverilog[0].removesuffix("iverilog") + "vvp"

    def simulate(out: str, top: str, extra: list, **limit) -> str:
        args = list(iverilog)
        args[args.index("-o") + 1] = str(work / out)
        run(args[:1] + ["-s", found[0][0], "-s", top] + args[1:] + [str(x) for x in extra], work, path)
        return run([vvp, str(work / out)], work, path, **limit)

    # The parameters' values, as the testbench sets them.
    values = {}
    if any(p for _, _, p in found):
        lines = [f'    $display("PARAM {i} {p} %0d", {tb}.{dut}.{p});'
                 for i, (tb, dut, params) in enumerate(found) for p in params]
        (work / "_params.v").write_text("module logix_params;\n  initial begin\n" + "\n".join(lines)
                                        + "\n    $finish;\n  end\nendmodule\n")
        for m in re.finditer(r"^PARAM (\d+) (\w+) (\S+)$",
                             simulate("_params.out", "logix_params", [work / "_params.v"]), re.M):
            values.setdefault(int(m[1]), []).append((m[2], m[3]))

    # The same synthesis as the build's, with those parameters.
    script = yosys["args"][yosys["args"].index("-p") + 1]
    m = re.search(r"design -save source; (synth_\w+.*?)(?: -json \"[^\"]*\"|; write_json \"[^\"]*\"); "
                  r"design -load source;", script)
    if not m:
        raise RuntimeError("Logix Engine's yosys script has changed: update shadow() for it")
    key = sha(VERSION, core.id, m[1], MODELS.read_bytes(), json.dumps(values), json.dumps(request["defines"], sort_keys=True),
              *(x for p in sorted(work.iterdir()) if p.is_file() and not p.name.startswith("_")
                and p.suffix not in CONSTRAINTS + (".toml", ".view", ".md") for x in (p.name, p.read_bytes())),
              tb_file)
    with memo.lock(key):
        known = memo.get(key)
        if known is None:
            known = simulate_circuit(core, yosys, m[1], values, outside, found, simulate, work, path)
            memo.put(key, known)
    return known


def simulate_circuit(core, yosys, synth, values, outside, found, simulate, work, path) -> str:
    files, body, cells = [], [], set()
    for i, (tb, dut, _) in enumerate(found):
        params = "".join(f" -chparam {k} {v}" for k, v in values.get(i, []))
        script = (
            f"hierarchy -top main{params}; " + "".join(f"blackbox {m}; " for m in outside)
            + f"setattr -mod -unset blackbox =main; {synth}; "
            f"write_json _circuit{i}.json; rename -top logix_circuit_{i}; "
            f"write_verilog -noattr _circuit{i}.v")
        args = list(yosys["args"])
        args[args.index("-p") + 1] = script
        args[args.index("-l") + 1] = str(work / f"_circuit{i}.log")
        run(args, work, path)
        top = top_module(work / f"_circuit{i}.json")
        cells |= {c["type"] for c in top["cells"].values()}
        body.append(shadow_verilog(tb, dut, i, top["ports"]))
        files.append(work / f"_circuit{i}.v")
    # compare/models.v models cells the tools' own library only declares.
    ours = set(modules(strip_comments(MODELS.read_text())))
    for f in files:
        f.write_text("`timescale 1ns / 1ps\n" + re.sub(
            r"^(\s*)(\w+)(?= (?:#\(|\\?\S+ \())",
            lambda m: m[1] + ("model_" + m[2] if "model_" + m[2] in ours else m[2]),
            f.read_text(), flags=re.M))
    library = Path(next(a for a in [str(core.folder / "oss-cad-suite/share/yosys" / d / "cells_sim.v")
                                    for d in ("ice40", "ecp5", "gowin", "xilinx")]
                        if synth.split()[0].removeprefix("synth_") == Path(a).parent.name))
    models = re.sub(r'`include "([^"]+)"', lambda m: (library.parent / m[1]).read_text(), library.read_text())
    known = modules(strip_comments(models))
    missing = sorted(c for c in cells if "model_" + c not in ours and c not in outside
                     and c != "$scopeinfo" and (c in without_models(models) or c not in known))
    if missing:
        raise Skip("no simulation model for " + ", ".join(missing))
    (work / "_shadow.v").write_text(
        "`timescale 1ns / 1ps\nmodule logix_shadow;\n  integer bad = 0, changes = 0;\n" + "\n".join(body)
        + '\n  always @(changes) if (changes % 100 == 0) begin $display("SHADOW ran: %0d output changes", changes); $fflush; end'
        + '\n  final $display("SHADOW done: %0d differences, %0d output changes", bad, changes);\nendmodule\n')
    out = simulate("_shadow.out", "logix_shadow", files + [MODELS, work / "_shadow.v"], timeout=CIRCUIT_SECONDS)
    if "\nCUT\n" in out:
        ran = re.findall(r"SHADOW ran: (\d+)", out)
        differs = re.findall(r"SHADOW differs: (.*)", out)
        if differs:
            return "DIFFERS: " + "; ".join(differs)
        if not ran or ran[-1] == "0":
            raise Skip(f"no output changed in the first {CIRCUIT_SECONDS} s")
        return "same (as far as it ran)"
    done = re.search(r"SHADOW done: (\d+) differences, (\d+) output changes", out)
    if not done:
        raise RuntimeError("the simulation didn't end: " + out[-300:])
    if int(done[1]):
        return "DIFFERS: " + "; ".join(re.findall(r"SHADOW differs: (.*)", out))
    if not int(done[2]):
        raise Skip("its outputs never change in the testbench")
    return "same"


def evaluate(engine: Engine, core: Core, project: Project, scratch: Path, memo) -> dict:
    # A folder of its own per design, whose name doesn't depend on the tools:
    # their messages and automatic names may hold it.
    work = scratch / project.folder.name
    shutil.rmtree(work, ignore_errors=True)
    shutil.copytree(project.folder, work)
    result = build(engine, core, project, work)
    yosys = result.pop("yosys", None)
    result["circuit"] = {}
    if yosys and not project.debug:
        for tb in project.testbenches:
            try:
                state = shadow(engine, core, project, yosys, tb, work, project.request(work), memo)
            except Skip as e:
                state = f"not checked: {e}"
            except (RuntimeError, EngineError) as e:
                state = f"FAILED: {normal(str(e), core)}"
            result["circuit"][tb] = state
    return result


# ---- Results on disk ----


class Memo:
    """Finished results by key, shared by the workers."""

    def __init__(self, folder: Path):
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self.guard, self.locks = threading.Lock(), collections.defaultdict(threading.Lock)

    def lock(self, key):
        with self.guard:
            return self.locks[key]

    def get(self, key):
        f = self.folder / f"{key}.json"
        return json.loads(f.read_text()) if f.is_file() else None

    def put(self, key, value):
        tmp = self.folder / f"{key}.{threading.get_ident()}.tmp"
        tmp.write_text(json.dumps(value))
        tmp.replace(self.folder / f"{key}.json")


def evaluate_all(core: Core, projects: list, args, work: Path) -> dict:
    os.environ["LOGIX_DEV_ENGINE_CORE_FOLDER"] = str(core.folder)
    memo = Memo(work / "results")
    script = sha(VERSION, args.engine_version)
    keys = {p.name: sha(script, core.id, p.hash)[:32] for p in projects}
    results = {p.name: r for p in projects if (r := memo.get(keys[p.name])) is not None}
    todo = [p for p in projects if p.name not in results]
    print(f"{core.name}: {len(todo)} designs to build, {len(results)} known", flush=True)
    if not todo:
        return results
    local, engines = threading.local(), []

    def start():
        n = threading.current_thread().name.rsplit("_", 1)[-1]
        local.scratch = work / f"scratch-{n}"
        local.engine = Engine(args.engine, str(work / f"engine-data-{n}"), ["--log-level", "error"])
        engines.append(local.engine)

    done = 0
    with concurrent.futures.ThreadPoolExecutor(args.jobs, initializer=start) as pool:
        jobs = {pool.submit(lambda p=p: evaluate(local.engine, core, p, local.scratch, memo)): p for p in todo}
        for job in concurrent.futures.as_completed(jobs):
            p = jobs[job]
            try:
                results[p.name] = job.result()
                memo.put(keys[p.name], results[p.name])
            except Exception as e:  # one design's trouble doesn't stop the others
                results[p.name] = {"error": f"compare-tools.py: {type(e).__name__}: {e}", "circuit": {}}
            done += 1
            bad = results[p.name]["error"] or [
                s for s in results[p.name]["circuit"].values() if not s.startswith(("same", "not checked"))]
            if bad or done % 20 == 0 or done == len(todo):
                print(f"{core.name}: {done}/{len(todo)} {p.name}" + (f": {str(bad)[:300]}" if bad else ""), flush=True)
    for e in engines:
        e.close()
    return results


# ---- The report ----


def report(old: Core, new: Core, a: dict, b: dict, families: dict) -> tuple:
    out = [f"# FPGA tools {old.name} and {new.name}", "",
           f"{len(a)} designs, each built with both. openXC7: {old.openxc7} and {new.openxc7}.", ""]
    look = 0

    def section(title, lines, needs_look=True, empty="None."):
        nonlocal look
        look += len(lines) if needs_look else 0
        out.extend([f"## {title}", ""] + ([f"- {x}" for x in lines[:60]] or [empty]) + [""])
        if len(lines) > 60:
            out.extend([f"- and {len(lines) - 60} more", ""])

    section("Builds that fail only with the new tools",
            [f"{n}: {b[n]['error']}" for n in a if b[n]["error"] and not a[n]["error"]])
    section("Builds that fail with both", [f"{n}: {b[n]['error']}" for n in a if b[n]["error"] and a[n]["error"]], False)
    section("Builds the new tools fix", [f"{n}: {a[n]['error']}" for n in a if a[n]["error"] and not b[n]["error"]], False)

    def bad(r):
        return {t: s for t, s in r["circuit"].items() if not s.startswith(("same", "not checked"))}
    section("Circuits that don't match their design only with the new tools",
            [f"{n}, {t}: {s}" for n in a for t, s in bad(b[n]).items() if t not in bad(a[n])])
    section("Circuits that don't match their design with both",
            [f"{n}, {t}: {s}" for n in a for t, s in bad(b[n]).items() if t in bad(a[n])], False)
    section("Circuits that don't match their design only with the old tools",
            [f"{n}, {t}: {s}" for n in a for t, s in bad(a[n]).items() if t not in bad(b[n])], False)
    states = collections.Counter(re.sub(r":.*", "", s) for r in b.values() for s in r["circuit"].values())
    why = collections.Counter(s for r in b.values() for s in r["circuit"].values() if s.startswith("not checked"))
    out.extend(["Testbenches run with the new tools' circuit: " + ", ".join(
        f"{n} {s}" for s, n in states.most_common()) + ".", ""]
        + [f"- {n} {s}" for s, n in why.most_common()] + [""])

    both = [n for n in a if "resources" in a[n] and "resources" in b[n]]
    section("Block RAMs with unknown bits only with the new tools",
            [f"{n}: {sum(x[2] for x in b[n]['rams'])} bits" for n in both
             if sum(x[2] for x in b[n]["rams"]) > sum(x[2] for x in a[n]["rams"])])
    section("Block RAM contents laid out differently",
            [n for n in both if a[n]["rams"] != b[n]["rams"]], False)

    def warnings(x, y):
        found = collections.defaultdict(list)
        for n in both:
            for w in set(x[n]["warnings"]) - set(y[n]["warnings"]):
                found[w].append(n)
        return [f"{w} ({len(d)}: {', '.join(d[:3])}{', …' if len(d) > 3 else ''})"
                for w, d in sorted(found.items(), key=lambda i: -len(i[1]))]
    section("New warnings", warnings(b, a))
    section("Warnings that are gone", warnings(a, b), False)

    size, speed = [], []
    for n in both:
        for kind in a[n]["resources"].keys() & b[n]["resources"].keys():
            x, y = a[n]["resources"][kind], b[n]["resources"][kind]
            if (kind in ("logic_cells", "luts", "flip_flops") and abs(y - x) >= max(20, 0.1 * x)) or (
                    kind not in ("logic_cells", "luts", "flip_flops") and x != y):
                size.append((y / x if x else 9, f"{n}: {kind} {x} → {y}"))
        for c in a[n]["clocks"].keys() & b[n]["clocks"].keys():
            x, y = a[n]["clocks"][c], b[n]["clocks"][c]
            if abs(y / x - 1) >= 0.25:
                speed.append((y / x, f"{n}: {c} {x:.1f} → {y:.1f} MHz"))
    section("Sizes that changed by 10% or more", [t for _, t in sorted(size, reverse=True)], False)
    section("Clock speeds that changed by 25% or more", [t for _, t in sorted(speed)], False)

    out.extend(["## By FPGA family", "", "| Family | Designs | Median size | Median clock speed |",
                "| --- | ---: | ---: | ---: |"])
    for family in sorted(set(families.values())):
        names = [n for n in both if families[n] == family]
        ratio = {"size": [], "speed": []}
        for n in names:
            kind = "logic_cells" if "logic_cells" in a[n]["resources"] else "luts"
            x, y = a[n]["resources"].get(kind), b[n]["resources"].get(kind)
            if x and y:
                ratio["size"].append(y / x - 1)
            ratio["speed"] += [b[n]["clocks"][c] / v - 1 for c, v in a[n]["clocks"].items() if c in b[n]["clocks"]]
        cells = [f"{statistics.median(v):+.1%}" if v else "" for v in ratio.values()]
        out.append(f"| {family} | {len(names)} | {cells[0]} | {cells[1]} |")
    return "\n".join(out) + "\n", look


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--old", required=True, help="the unpacked logix-core in use")
    ap.add_argument("--new", required=True, help="the unpacked logix-core to evaluate")
    ap.add_argument("--engine", required=True, help="the folder holding logix-engine")
    ap.add_argument("--examples", required=True, help="Logix IDE's examples folder")
    ap.add_argument("--catalog", help="a logix-catalog folder (default: the released one)")
    ap.add_argument("--filter", default="", help="only designs whose <board>/<name> matches this regex")
    ap.add_argument("--jobs", type=int, default=3, help="designs built at a time")
    ap.add_argument("--work", default="~/.logix/core-dev/compare", help="results and scratch files")
    args = ap.parse_args()

    work = Path(args.work).expanduser().resolve()
    work.mkdir(parents=True, exist_ok=True)
    args.engine = str(Path(args.engine).expanduser().resolve() / "logix-engine")
    if args.catalog:
        os.environ["LOGIX_DEV_CATALOG_FOLDER"] = str(Path(args.catalog).expanduser().resolve())
    old, new = Core(args.old), Core(args.new)
    projects = find_projects(REPO / "compare" / "regressions") + find_projects(Path(args.examples).expanduser().resolve())
    projects = [p for p in projects if re.search(args.filter, p.name)]
    if not projects:
        sys.exit("No design matches")

    os.environ["LOGIX_DEV_ENGINE_CORE_FOLDER"] = str(old.folder)
    with Engine(args.engine, str(work / "engine-data-0"), ["--log-level", "error"]) as engine:
        args.engine_version = engine.call("get_engine_info")["engine_version"]
        catalog = engine.call("get_catalog", boards={"fetch": True}, fpgas={"fetch": True})
    families = {}
    for p in projects:
        board = catalog["boards"].get(p.settings["board"])
        families[p.name] = catalog["fpgas"][board["fpga_id"]]["family"] if board else "custom board"

    a = evaluate_all(old, projects, args, work)
    b = evaluate_all(new, projects, args, work)
    order = [p.name for p in projects]
    text, look = report(old, new, {n: a[n] for n in order}, {n: b[n] for n in order}, families)
    target = work / f"report-{old.name}-{new.name}.md"
    target.write_text(text)
    print(text)
    print(f"Report: {target}")
    print(f"{look} things to look at" if look else "Nothing to look at")
    return 1 if look else 0


if __name__ == "__main__":
    sys.exit(main())
