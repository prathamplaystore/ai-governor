"""Telling you, and your own scripts, what happened.

notify   your phone or chat: a webhook (POST {"text": ...}) and/or a command run with the text as its
         last argument. Put secrets in an environment variable and name it in webhook_url_env, so the
         config file holds no keys.
hooks    on_state_change: a command run on every state change with AIGOV_STATE, AIGOV_PREVIOUS and
         AIGOV_REASON in its environment, for anything the governor does not do itself.
Both run in the background and never block or crash the service.
"""

import json
import os
import subprocess
import threading
import urllib.request

from . import state, winapi


def _webhook_url(cfg):
    n = cfg.get("notify", {})
    return os.environ.get(n.get("webhook_url_env") or "", "") or n.get("webhook_url") or ""


def send(cfg, text):
    n = cfg.get("notify", {})
    url, cmd = _webhook_url(cfg), list(n.get("command") or [])
    if not url and not cmd:
        return

    def _run():
        if url:
            try:
                req = urllib.request.Request(
                    url,
                    data=json.dumps({"text": text, "content": text}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                urllib.request.urlopen(req, timeout=15).close()
            except Exception as ex:
                state.log("notify failed", "", f"webhook: {str(ex)[:150]}")
        if cmd:
            try:
                r = subprocess.run(
                    cmd + [text],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=60,
                    creationflags=winapi.NO_WINDOW,
                )
                if r.returncode:
                    state.log("notify failed", "", f"command exit {r.returncode}")
            except Exception as ex:
                state.log("notify failed", "", f"command: {str(ex)[:150]}")

    threading.Thread(target=_run, daemon=True).start()


def state_hook(cfg, new, previous, reason):
    cmd = list(cfg.get("hooks", {}).get("on_state_change") or [])
    if not cmd:
        return
    env = dict(os.environ, AIGOV_STATE=new, AIGOV_PREVIOUS=previous or "", AIGOV_REASON=reason)

    def _run():
        try:
            subprocess.run(
                cmd,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=120,
                creationflags=winapi.NO_WINDOW,
            )
        except Exception as ex:
            state.log("hook failed", new, str(ex)[:150])

    threading.Thread(target=_run, daemon=True).start()
