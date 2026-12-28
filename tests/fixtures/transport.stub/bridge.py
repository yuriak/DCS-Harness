"""In-memory third-party example. No account, network, process or model."""

sent = []


def probe(options):
    return {"fixture": True, "installed": True}


def bind(options, client_session, workspace):
    if options.get("parent") or client_session != "primary":
        raise PermissionError
    return dict(options, active=True, client_session=client_session)


def heartbeat(endpoint):
    return {
        "state": endpoint.get("state", "idle"),
        "transport": "native_notification",
        "capabilities": {
            "idle_wake": True,
            "busy_steer": True,
            "tool_boundary": True,
            "pull": endpoint.get("pull", False),
            "next_turn": False,
            "can_observe_busy": True,
            "receipt_kind": "fixture",
        },
    }


def deliver(endpoint, pointer, method, current):
    if not current() or not endpoint["active"]:
        return {"attempt": "suppressed"}
    sent.append((method, pointer.copy()))
    if endpoint.get("fail_after_submit"):
        raise TimeoutError
    return {
        "attempt": "submitted" if endpoint.get("pull") else "accepted",
        "turn_id": "fixture-turn",
    }


def unbind(endpoint):
    endpoint["active"] = False
