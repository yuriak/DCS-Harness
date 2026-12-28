"""Short-lived isolated authoring process. Only accepts a checked, private copy."""

import contextlib
import json
import sys
from importlib.metadata import version
from pathlib import Path

sys.path.insert(
    0,
    str(
        Path(__file__).resolve().parents[4]
        / "skills/integration/assets/mission-authoring"
    ),
)


def main(request):
    import dcs
    from dcs.planes import plane_map
    from dcs.terrain import Caucasus
    from formation_geometry import place_group_units
    from mission_validator import validate_mission_structure
    from payload_application import apply_group_loadout

    path = Path("candidate.miz")
    if request.get("create"):
        spec = request["create"]
        mission = dcs.Mission(Caucasus())
        mission.random_weather = False
        mission.weather.season_temperature = 20
        anchor = dcs.Point(-280000, 680000, mission.terrain)
        group = mission.flight_group_inflight(
            mission.country(spec["country"]),
            "TestFlight",
            plane_map[spec["aircraft"]],
            anchor,
            4000,
            792,
            group_size=spec["count"],
        )
        group.units[0].set_player()
        place_group_units(
            group, anchor, [(100 * i, -100 * i) for i in range(spec["count"])]
        )
        group.add_waypoint(dcs.Point(-260000, 680000, mission.terrain), 4000, 792)
        if spec["pylons"] is not None:
            apply_group_loadout(group, spec["pylons"])
        if spec["scripts"]:
            trigger = dcs.triggers.TriggerStart(comment="Order markers")
            for name in spec["scripts"]:
                marker = Path(name)
                marker.write_text("-- Order marker " + name + "\n", encoding="utf-8")
                trigger.actions.append(
                    dcs.action.DoScriptFile(
                        mission.map_resource.add_resource_file(marker)
                    )
                )
            mission.triggerrules.triggers.append(trigger)
        if path.exists() or not mission.save(str(path)):
            raise ValueError("Candidate save failed")
    result = {"status": "pass", "version": version("pydcs")}
    mission = dcs.Mission()
    status = mission.load_file(str(path))
    result["warnings"] = [
        str(getattr(message, "message", message))[:256] for message in status[:64]
    ]
    contract = request.get("contract")
    if contract:
        result["contract"] = validate_mission_structure(
            mission, miz_path=path, **contract
        )
    return result


if __name__ == "__main__":
    try:
        with contextlib.redirect_stdout(sys.stderr):
            result = main(json.load(sys.stdin))
    except Exception as exc:
        result = {
            "status": "unavailable" if isinstance(exc, ImportError) else "fail",
            "exception": type(exc).__name__,
            "reason": str(exc)[:256],
        }
    print(json.dumps(result, default=str, allow_nan=False))
