"""The things the governor controls, built from the "workloads" list in the config.

One workload may be the *primary*: the model that runs whenever the GPU is free. The governor
starts it when ACTIVE and kills it the moment the state leaves ACTIVE (a game should not wait for
a graceful unload). Every other workload is *secondary*: it is never started, only stopped while
one of its stop_on triggers is present ("game", "render", "gpu_app", "priority_user").

Types:
  process   a program you name: match by exe name (and optionally part of its command line)
  lmstudio  LM Studio: unload every loaded model with its `lms` CLI
  comfyui   ComfyUI servers: interrupt, clear the queue, free models (its HTTP API)
  ollama    Ollama: unload every loaded model (its HTTP API)

Only processes owned by the Windows account the governor runs as are ever touched.
"""

import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request

import psutil

from . import state, winapi

TRIGGER_KINDS = ("game", "render", "gpu_app", "priority_user")
ME = (os.environ.get("USERNAME") or "").lower()


def mine(p):
    try:
        return (p.username() or "").split("\\")[-1].lower() == ME
    except psutil.Error:
        return False  # other accounts' processes are not readable without admin: never ours


def _post(url, body, timeout=10):
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _pids_named(*prefixes):
    out = set()
    for p in psutil.process_iter(["pid", "name"]):
        if (p.info["name"] or "").lower().startswith(prefixes) and mine(p):
            out.add(p.info["pid"])
    return out


def _get_json(url, timeout=5):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


class Workload:
    type = "?"

    def __init__(self, spec):
        self.spec = spec
        self.name = spec.get("name") or self.type
        self.role = spec.get("role", "secondary")
        self.stop_on = set(spec.get("stop_on", ["game", "render", "priority_user"]))
        bad = self.stop_on - set(TRIGGER_KINDS)
        if bad:
            raise ValueError(
                f"workload {self.name!r}: unknown stop_on {sorted(bad)} (use {', '.join(TRIGGER_KINDS)})"
            )

    def pids(self):
        """PIDs of this workload's own processes (owned by this account)."""
        return set()

    def own_pids(self):
        """PIDs whose GPU use is this workload's own: it is never stopped for holding the GPU itself."""
        return self.pids()

    def running(self):
        return bool(self.pids())

    def stop(self):
        """Stop or unload. Returns a list of what was stopped (empty: nothing was running)."""
        return []


class ProcessWorkload(Workload):
    type = "process"

    def __init__(self, spec):
        super().__init__(spec)
        m = spec.get("match") or {}
        self.exe = (m.get("exe") or "").lower()
        self.cmd_has = m.get("cmdline_contains") or ""
        if not self.exe:
            raise ValueError(f"workload {self.name!r}: a process workload needs match.exe")
        self.start_cmd = spec.get("start") or []
        self.vram_gb = float(spec.get("vram_gb", 0))
        self.commit_pct = float(spec.get("commit_pct", 0))
        self._starting = threading.Event()
        self._last_start = 0.0

    def procs(self):
        out = []
        for p in psutil.process_iter(["name", "cmdline"]):
            try:
                if (p.info["name"] or "").lower() != self.exe:
                    continue
                if self.cmd_has and self.cmd_has not in " ".join(p.info["cmdline"] or []):
                    continue
                if mine(p):
                    out.append(p)
            except (psutil.Error, TypeError):
                pass
        return out

    def pids(self):
        return {p.pid for p in self.procs()}

    def stop(self):
        procs = self.procs()
        for p in procs:
            try:
                p.kill()
            except psutil.Error:
                pass
        psutil.wait_procs(procs, timeout=5)
        return [f"{self.name} (pid {p.pid})" for p in procs]

    def start_check(self, cfg, gpu_memory=winapi.gpu_memory, memory=winapi.memory):
        """(ok, detail): refuse a start that would not fit in GPU memory or would push commit past max_commit_pct."""
        _, used = gpu_memory()
        if self.vram_gb and used is not None:
            free = cfg["vram_total_gb"] - used
            if free < self.vram_gb:
                return (
                    False,
                    f"{free:.1f} GB GPU memory free, {self.name} needs ~{self.vram_gb:.0f} GB",
                )
        if self.commit_pct:
            try:
                _, commit = memory()
            except Exception:
                return True, "commit unreadable"
            if commit + self.commit_pct > cfg["max_commit_pct"]:
                return False, (
                    f"commit {commit:.0f} % + ~{self.commit_pct:.0f} for {self.name} "
                    f"would pass {cfg['max_commit_pct']:.0f} %"
                )
        return True, "fits"

    def start(self, cfg, on_done=None):
        """Start in the background, at most once per start_backoff_seconds so a refusal never becomes a retry storm."""
        if not self.start_cmd or self._starting.is_set() or self.running():
            return False
        if time.time() - self._last_start < cfg["start_backoff_seconds"]:
            return False
        ok, why = self.start_check(cfg)
        self._last_start = time.time()
        if not ok:
            state.log("start refused", "ACTIVE", f"{self.name}: {why}")
            return False
        self._starting.set()

        def _run():
            try:
                # No pipes: a server that inherits them would block us until it exits.
                p = subprocess.Popen(
                    self.start_cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=winapi.NO_WINDOW,
                    cwd=self.spec.get("cwd") or None,
                )
                t0 = time.time()
                while time.time() - t0 < float(self.spec.get("start_timeout_seconds", 120)):
                    if self.running():
                        state.log(
                            "started", "ACTIVE", f"{self.name} after {time.time() - t0:.1f} s"
                        )
                        return
                    if p.poll() not in (None, 0):
                        break
                    time.sleep(1)
                state.log(
                    "start failed",
                    "ACTIVE",
                    f"{self.name}: not running after the start command"
                    + (f" (exit {p.returncode})" if p.returncode not in (None, 0) else ""),
                )
                if on_done:
                    on_done(f"{self.name} did not start. Check its start command.")
            except Exception as ex:
                state.log("start failed", "ACTIVE", f"{self.name}: {str(ex)[:160]}")
            finally:
                self._starting.clear()

        threading.Thread(target=_run, daemon=True).start()
        return True


class LMStudioWorkload(Workload):
    type = "lmstudio"

    def _lms(self, *args, timeout=60):
        exe = shutil.which("lms") or os.path.join(
            os.path.expanduser("~"), ".lmstudio", "bin", "lms.exe"
        )
        r = subprocess.run(
            [exe, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            creationflags=winapi.NO_WINDOW,
        )
        return r.returncode, r.stdout or ""

    def _app_running(self):
        # Only ask LM Studio when this account runs it: the lms CLI may otherwise start it.
        return any(
            (p.info["name"] or "").lower() == "lm studio.exe" and mine(p)
            for p in psutil.process_iter(["name"])
        )

    def loaded(self):
        if not self._app_running():
            return []
        rc, out = self._lms("ps", "--json")
        try:
            data = json.loads(out[out.index("[") :]) if rc == 0 else []
        except ValueError:
            data = []
        return [m.get("identifier") or m.get("modelKey") or "?" for m in data]

    def running(self):
        try:
            return bool(self.loaded())
        except Exception:
            return False

    def pids(self):
        return _pids_named("lm studio", "llmworker", "lms")

    def stop(self):
        try:
            models = self.loaded()
            if models:
                self._lms("unload", "--all")
            return [f"LM Studio model {m}" for m in models]
        except Exception as ex:
            state.log("stop failed", "", f"{self.name}: {str(ex)[:120]}")
            return []


class ComfyUIWorkload(Workload):
    type = "comfyui"

    def servers(self):
        """(pid, port) of ComfyUI servers owned by this account."""
        out = []
        for p in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                cmd = p.info["cmdline"] or []
                if not any(a.replace("\\", "/").endswith("main.py") for a in cmd):
                    continue
                if (
                    "comfyui" not in " ".join(cmd).lower()
                    and "comfyui" not in (p.cwd() or "").lower()
                ):
                    continue
                if not mine(p):
                    continue
                m = re.search(r"--port[ =](\d+)", " ".join(cmd))
                out.append(
                    (p.info["pid"], int(m.group(1)) if m else int(self.spec.get("port", 8188)))
                )
            except (psutil.Error, TypeError):
                pass
        return out

    def running(self):
        return bool(self.servers())

    def pids(self):
        return {pid for pid, _ in self.servers()}

    def stop(self):
        done = []
        for pid, port in self.servers():
            base = f"http://127.0.0.1:{port}"
            try:
                _post(base + "/interrupt", {})
                _post(base + "/queue", {"clear": True})
                _post(base + "/free", {"unload_models": True, "free_memory": True})
                done.append(f"ComfyUI :{port} (interrupted, queue cleared, models freed)")
            except Exception as ex:
                state.log("stop failed", "", f"ComfyUI :{port} (pid {pid}): {str(ex)[:100]}")
        return done


class OllamaWorkload(Workload):
    type = "ollama"

    @property
    def url(self):
        return (self.spec.get("url") or "http://127.0.0.1:11434").rstrip("/")

    def loaded(self):
        try:
            return [
                m.get("name") or m.get("model")
                for m in _get_json(self.url + "/api/ps").get("models", [])
            ]
        except Exception:
            return []

    def running(self):
        return bool(self.loaded())

    def pids(self):
        return _pids_named("ollama")

    def stop(self):
        done = []
        for m in self.loaded():
            try:
                _post(self.url + "/api/generate", {"model": m, "keep_alive": 0}, timeout=30)
                done.append(f"Ollama model {m}")
            except Exception as ex:
                state.log("stop failed", "", f"Ollama {m}: {str(ex)[:100]}")
        return done


TYPES = {c.type: c for c in (ProcessWorkload, LMStudioWorkload, ComfyUIWorkload, OllamaWorkload)}


def build(cfg):
    """(primary or None, [secondaries]) from cfg["workloads"]. Disabled entries ("enabled": false) are skipped."""
    primary, secondaries = None, []
    for spec in cfg.get("workloads", []):
        if not spec.get("enabled", True):
            continue
        cls = TYPES.get(spec.get("type"))
        if not cls:
            raise ValueError(
                f"workload {spec.get('name')!r}: unknown type {spec.get('type')!r} "
                f"(use {', '.join(TYPES)})"
            )
        w = cls(spec)
        if w.role == "primary":
            if primary:
                raise ValueError("only one workload can be the primary")
            if not isinstance(w, ProcessWorkload):
                raise ValueError(f"workload {w.name!r}: the primary must be a process workload")
            primary = w
        else:
            secondaries.append(w)
    return primary, secondaries
