"""Opt-in, same-origin control surface. No generic browser dispatch."""

import json
import secrets
import time
import threading
from pathlib import Path
from urllib.parse import urlsplit, parse_qs


class Panel:
    def __init__(self, rt):
        self.runtime = rt
        self.origin = ""
        self.until = 0
        self.lock = threading.Lock()
        self.token = None
        self.cache = {}
        self.dependencies = {}

    def command(self, command):
        if command == "start":
            from .routes import dependencies

            self.dependencies = dependencies()
            self.until = time.monotonic() + 1800
            self.token = secrets.token_urlsafe(32)
        if command == "stop":
            self.until = 0
            self.token = None
        return {
            "enabled": self.until > time.monotonic(),
            "url": self.origin + "/ui/",
            "remaining_s": max(0, int(self.until - time.monotonic())),
        }

    def snapshot(self, cursor):
        rt = self.runtime
        session = rt.control.snapshot()
        inventory = rt.addons.invoke("list", {})
        from .sources import source

        _, origin, catalog = source(rt.repository_root)
        safe_packages = []
        for row in inventory["addons"]:
            safe_packages.append(
                {
                    k: v
                    for k, v in row.items()
                    if k not in {"source", "external", "entrypoints", "resources"}
                }
            )
        agent = rt.connected.snapshot()
        facts = []
        for p, c, field in (
            ("events", "recent", "events"),
            ("f10", "recent", "inputs"),
        ):
            if p not in rt.status()["plugins"]:
                continue
            result = rt.dispatch(p, c, {"limit": 12})
            if result.ok:
                facts.extend(
                    {
                        **{
                            k: item.get(k)
                            for k in (
                                "mission_time",
                                "session_id",
                                "id",
                                "event_type",
                                "input_id",
                                "action",
                                "acknowledged",
                            )
                        },
                        "source": p,
                    }
                    for item in result.data[field]
                    if str(item.get("session_id")) == session["session_epoch"]
                )
        ops = rt.control.command("history", {})["operations"][-20:]
        sections = {
            "session": session,
            "agent": agent,
            "addons": safe_packages,
            "collection": {
                "kind": origin["kind"],
                "items": [
                    dict(id=i["id"], title=i["title"])
                    for i in catalog
                    if i["id"] not in rt.addons.records
                ],
            },
            "mission": rt.artifact_summary,
            "activity": facts
            + [{**op, "source": "operations"} for op in reversed(ops)],
            "diagnostics": {
                "setup": rt.context.environment_ready,
                "cleanup": dict(inventory["residuals"]),
                "leases": inventory["leases"],
                "dependencies": {
                    k: v["installed"] for k, v in self.dependencies.items()
                },
                "collectors": {
                    k: {
                        "state": v["state"],
                        "tasks": {
                            n: t["state"] for n, t in v["background_tasks"].items()
                        },
                    }
                    for k, v in rt.status()["plugins"].items()
                },
            },
        }
        with self.lock:
            previous = self.cache.get(cursor, {})
            version = secrets.token_hex(8)
            self.cache[version] = sections
            if len(self.cache) > 32:
                self.cache.pop(next(iter(self.cache)))
            return {
                "api": 2,
                "cursor": version,
                "updated": time.time(),
                "remaining_s": max(0, int(self.until - time.monotonic())),
                "delta": {k: v for k, v in sections.items() if previous.get(k) != v},
            }

    def get(self, h, path):
        token = self.token
        if (
            not token
            or self.until <= time.monotonic()
            or h.headers.get("Sec-Fetch-Site", "none") not in {"same-origin", "none"}
        ):
            return h.send_error(403)
        if path == "/ui/state":
            if not self.authorized(h):
                return h.send_error(403)
            cursor = parse_qs(urlsplit(h.path).query).get("cursor", [""])[0]
            return h._write_json(200, self.snapshot(cursor))
        files = {
            "/ui/": ("index.html", "text/html"),
            "/ui/panel.css": ("panel.css", "text/css"),
            "/ui/panel.js": ("panel.js", "text/javascript"),
        }
        if path not in files:
            return h.send_error(404)
        filename, mime = files[path]
        data = (Path(__file__).with_name("web") / filename).read_bytes()
        if filename == "index.html":
            data = data.replace(b"__CSRF__", token.encode())
        h.send_response(200)
        h.send_header(
            "Content-Security-Policy",
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; object-src 'none'",
        )
        h.send_header("X-Content-Type-Options", "nosniff")
        h.send_header("Cache-Control", "no-store")
        h.send_header("Referrer-Policy", "no-referrer")
        h.send_header("Content-Type", mime + "; charset=utf-8")
        h.send_header("Content-Length", str(len(data)))
        h.end_headers()
        h.wfile.write(data)

    def authorized(self, h):
        token = self.token
        return (
            token
            and time.monotonic() < self.until
            and secrets.compare_digest(
                h.headers.get("X-Panel", "").encode(), token.encode()
            )
        )

    def post(self, h):
        if not self.authorized(h) or h.headers.get_all("Origin") != [self.origin]:
            return h.send_error(403)
        try:
            size = int(h.headers.get("Content-Length", "0"))
            if not 0 < size <= 2048:
                raise ValueError
            body = json.loads(h.rfile.read(size))
            action = body["action"]
            if action in ("pause", "stop", "takeover", "mute", "resume"):
                p = "control"
                args = {
                    k: body[k]
                    for k in (
                        "workspace_id",
                        "generation",
                        "resident_instance_id",
                        "session_epoch",
                        "muted",
                    )
                    if k in body
                }
                if action == "resume" and not self.runtime.control.can_resume():
                    return h.send_error(403)
            elif action == "disconnect":
                p = "agent"
                args = {
                    "binding_id": body["binding_id"],
                    "generation": body["generation"],
                }
            elif action in ("plan", "disable", "enable"):
                if not isinstance(body["id"], str):
                    raise ValueError
                p = "addons"
                args = {"id": body["id"]}
                if action != "plan":
                    args["expected_digest"] = body["digest"]
            else:
                return h.send_error(403)
        except (ValueError, TypeError, KeyError, RecursionError):
            return h.send_error(400)
        if p == "addons" and action == "enable":
            # The browser may re-enable only an already reviewed plan.
            record = self.runtime.addons.records.get(args["id"])
            if not record or record.get("trusted") != record["digest"]:
                return h.send_error(403)
        result = self.runtime.dispatch(p, action, args)
        if result.ok and p == "addons":
            if action == "plan":
                for item in result.data["packages"]:
                    item.pop("source", None)
            elif action == "enable":
                result.data["package"].pop("source", None)
        h._write_json(200, result.to_dict())
