"""Database layer tests."""

from __future__ import annotations

from app.crops import DEFAULT_CROPS
from app.db import Database


def make_db(tmp_path) -> Database:
    db = Database(tmp_path / "test.db")
    db.init()
    return db


def test_seed_crops_is_idempotent(tmp_path):
    db = make_db(tmp_path)
    db.seed_crops(DEFAULT_CROPS)
    db.seed_crops(DEFAULT_CROPS)
    crops = db.list_crops()
    assert [c.id for c in crops] == ["leafy_greens", "tomatoes", "herbs"]
    assert db.get_crop("herbs").moisture_min == 35.0
    assert db.get_crop("nope") is None


def test_settings_kv_and_json(tmp_path):
    db = make_db(tmp_path)
    assert db.get_setting("missing") is None
    db.set_setting("active_crop", "herbs")
    assert db.get_setting("active_crop") == "herbs"
    db.set_setting("active_crop", "tomatoes")
    assert db.get_setting("active_crop") == "tomatoes"
    db.set_json_setting("runtime_state", {"pump_on": True, "n": 1})
    assert db.get_json_setting("runtime_state") == {"pump_on": True, "n": 1}
    db.set_setting("broken_json", "{not json")
    assert db.get_json_setting("broken_json") is None


def insert_readings(db: Database, n: int = 10, start: float = 1000.0):
    for i in range(n):
        db.insert_telemetry(
            ts=start + i,
            soil_moisture=float(i * 10),
            temperature=25.0 + i,
            humidity=50.0,
            tank_level=100.0 - i,
            pump_on=bool(i % 2),
            mode="auto",
            crop_id="leafy_greens",
            reason_code="low_moisture" if i % 2 else "moisture_ok",
        )


def test_telemetry_insert_last_and_history(tmp_path):
    db = make_db(tmp_path)
    assert db.last_telemetry() is None
    insert_readings(db, 10)
    last = db.last_telemetry()
    assert last["ts"] == 1009.0
    assert last["soil_moisture"] == 90.0
    assert last["pump_on"] is True  # i=9 odd

    hist = db.history(since_ts=0, max_points=50)
    assert len(hist) == 10
    assert hist[0]["ts"] == 1000.0 and hist[-1]["ts"] == 1009.0
    assert hist[1]["pump_on"] is True and hist[0]["pump_on"] is False

    # Time window filter
    assert [p["ts"] for p in db.history(since_ts=1005.5, max_points=50)] == [1006.0, 1007.0, 1008.0, 1009.0]


def test_history_downsampling(tmp_path):
    db = make_db(tmp_path)
    insert_readings(db, 10)
    hist = db.history(since_ts=0, max_points=5)
    assert len(hist) == 5  # pairs (0,1), (2,3), ...
    assert hist[0]["ts"] == 1000.5
    assert hist[0]["soil_moisture"] == 5.0
    assert hist[0]["pump_on"] is True  # any(False, True)
    assert hist[1]["ts"] == 1002.5
    assert hist[1]["soil_moisture"] == 25.0
    assert hist[4]["ts"] == 1008.5
    assert hist[4]["soil_moisture"] == 85.0
    assert hist[4]["pump_on"] is True
    assert hist[4]["mode"] == "auto"

    # Downsampled count never exceeds max_points
    assert len(db.history(since_ts=0, max_points=3)) <= 3


def test_prune_telemetry(tmp_path):
    db = make_db(tmp_path)
    insert_readings(db, 10)
    removed = db.prune_telemetry(1005.0)
    assert removed == 5
    remaining = db.history(since_ts=0, max_points=50)
    assert [p["ts"] for p in remaining] == [1005.0, 1006.0, 1007.0, 1008.0, 1009.0]


def test_events_insert_list_prune(tmp_path):
    db = make_db(tmp_path)
    e1 = db.insert_event(ts=100.0, severity="info", code="pump_started", message="started", data={"a": 1})
    e2 = db.insert_event(ts=200.0, severity="critical", code="low_water_lockout", message="locked")
    assert e1["id"] < e2["id"]
    assert e2["data"] == {}
    events = db.list_events(10)
    assert [e["code"] for e in events] == ["low_water_lockout", "pump_started"]  # newest first
    assert events[1]["data"] == {"a": 1}
    assert len(db.list_events(1)) == 1
    assert db.prune_events(150.0) == 1
    assert [e["code"] for e in db.list_events(10)] == ["low_water_lockout"]
