"""Guru dipilih lewat id (bukan nama) di semua request.

Bagian 1 tidak butuh database. Bagian 2 (integrasi) berjalan HANYA bila TEST_DB_URL diisi, mis.
    TEST_DB_URL=mysql+pymysql://root:@127.0.0.1:3306/teacher_scheduling_test python3 -m pytest tests -q
Nama database harus mengandung 'test' karena tes mengosongkan semua tabel.
"""
import os
from datetime import datetime

import pytest
from pydantic import ValidationError

from app.core.errors import BadRequest
from app.models.entities import Teacher
from app.schemas.people import AvailabilityItem
from app.schemas.schedule import ManualScheduleRequest, ScheduleRequest, SessionUpdate
from app.services.generation_service import GenerationService
from app.services.teacher_resolver import TeacherResolver


# ------------------------------------------------------------------ bagian 1: tanpa database

class FakeTeachers:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows


ROWS = [Teacher(1, "Mr Tama"), Teacher(2, "Ms Ani"), Teacher(3, "Mr Lama", datetime(2026, 1, 1))]


def resolver():
    return TeacherResolver(FakeTeachers(ROWS))


def test_resolve_ids_keeps_input_order():
    assert resolver().resolve_ids([2, 1]) == [(2, "Ms Ani"), (1, "Mr Tama")]


def test_resolve_ids_unknown_is_400():
    with pytest.raises(BadRequest) as e:
        resolver().resolve_ids([1, 99])
    assert "99" in e.value.detail


def test_resolve_ids_deleted_teacher_is_400():
    with pytest.raises(BadRequest) as e:
        resolver().resolve_ids([3])
    assert "dihapus" in e.value.detail


def test_resolve_ids_duplicates():
    assert resolver().resolve_ids([1, 1, 2]) == [(1, "Mr Tama"), (2, "Ms Ani")]
    with pytest.raises(BadRequest):
        resolver().resolve_ids([1, 1], reject_duplicates=True)


def test_resolve_ids_rejects_names_and_bool():
    for bad in ("Mr Tama", True, 1.5):
        with pytest.raises(BadRequest):
            resolver().resolve_ids([bad])


def test_schemas_require_integer_ids():
    school = [{"school_name": "SD A", "sessions": []}]
    with pytest.raises(ValidationError):
        ScheduleRequest(available_teachers=["Mr Tama"], day="SENIN", schools=school)
    with pytest.raises(ValidationError):
        ManualScheduleRequest(day="SENIN", school_name="SD A", class_name="1A",
                              time_slot="07:00-08:00", teachers=["Mr Tama"])
    with pytest.raises(ValidationError):
        SessionUpdate(teachers=["Mr Tama"])
    with pytest.raises(ValidationError):
        AvailabilityItem(teacher_name="Mr Tama", teacher_id=0, day="SENIN", ranges=[])
    ok = ScheduleRequest(available_teachers=[1, 2], teacher_priority={"2": 5}, day="SENIN", schools=school)
    assert ok.available_teachers == [1, 2] and ok.teacher_priority == {2: 5}


def test_priorities_map_ids_to_names_and_warn_on_unknown():
    warnings = []
    out = GenerationService._priorities({1: 5, 9: 4}, [(1, "Mr Tama"), (2, "Ms Ani")], warnings)
    assert out == {"Mr Tama": 5}
    assert any("9" in w for w in warnings)
    with pytest.raises(BadRequest):
        GenerationService._priorities({1: 6}, [(1, "Mr Tama")], [])


# ------------------------------------------------------------------ bagian 2: integrasi (MySQL/MariaDB)

DB_URL = os.environ.get("TEST_DB_URL")
integration = pytest.mark.skipif(not DB_URL, reason="isi TEST_DB_URL untuk menjalankan tes integrasi")

TABLES = ["teacher_workload", "teacher_schedules", "assignments",
          "sessions", "classes", "users", "schools", "teachers"]


@pytest.fixture
def api():
    from fastapi.testclient import TestClient
    from sqlalchemy import text

    from app.core.container import container
    from app.core.database import Database
    from app.main import app

    if "test" not in DB_URL.rsplit("/", 1)[-1].split("?")[0].lower():
        raise RuntimeError("TEST_DB_URL harus menunjuk ke database KHUSUS TES (nama berisi 'test').")
    for name in list(container.__dict__):           # buang service yang sudah ter-cache
        del container.__dict__[name]
    container.db = Database(DB_URL)
    ddl = open(os.path.join(os.path.dirname(__file__), "..", "sql", "schema.sql")).read()
    with container.db.engine.begin() as conn:
        for stmt in [s.strip() for s in ddl.split(";") if s.strip()]:
            conn.execute(text(stmt))
        conn.execute(text("SET FOREIGN_KEY_CHECKS=0"))
        for t in TABLES:
            conn.execute(text(f"TRUNCATE TABLE {t}"))
        conn.execute(text("SET FOREIGN_KEY_CHECKS=1"))
    container.users.create("admin", "password-admin-1", "admin")
    client = TestClient(app, raise_server_exceptions=False)
    token = client.post("/api/auth/login", json={"username": "admin", "password": "password-admin-1"}).json()
    client.headers["Authorization"] = "Bearer " + token["access_token"]
    yield client
    for name in list(container.__dict__):
        del container.__dict__[name]


def add_teacher(api, name):
    r = api.post("/api/teachers", json={"name": name, "confirm_new": True})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def sessions_payload(*slots, school="SD A"):
    return [{"school_name": school, "sessions": [
        {"time_slot": s, "duration_minutes": 60, "class_name": c, "required_teachers_count": n}
        for s, c, n in slots]}]


@integration
def test_availability_uses_teacher_id(api):
    tama = add_teacher(api, "Mr Tama")
    r = api.post("/api/teachers/availability",
                 json=[{"teacher_id": tama, "day": "SENIN", "ranges": [["07:00", "10:00"]]}])
    assert r.status_code == 200 and r.json() == {"saved": 1}
    r = api.post("/api/teachers/availability",
                 json=[{"teacher_id": 999, "day": "SENIN", "ranges": [["07:00", "10:00"]]}])
    assert r.status_code == 400 and "999" in r.json()["detail"]
    r = api.post("/api/teachers/availability",
                 json=[{"teacher_name": "Mr Tama", "day": "SENIN", "ranges": [["07:00", "10:00"]]}])
    assert r.status_code == 422


@integration
def test_available_returns_ids(api):
    tama, ani = add_teacher(api, "Mr Tama"), add_teacher(api, "Ms Ani")
    api.post("/api/teachers/availability",
             json=[{"teacher_id": tama, "day": "SENIN", "ranges": [["07:00", "10:00"]]}])
    r = api.get("/api/teachers/available", params={"day": "SENIN", "start": "08:00", "end": "09:00"})
    body = r.json()
    assert body["tersedia"] == [{"id": tama, "name": "Mr Tama"}]
    assert body["belum_ada_data_ketersediaan"] == [{"id": ani, "name": "Ms Ani"}]


@integration
def test_manual_with_ids(api):
    tama, ani = add_teacher(api, "Mr Tama"), add_teacher(api, "Ms Ani")
    body = {"day": "SENIN", "school_name": "SD A", "class_name": "1A", "time_slot": "07:00 - 08:00",
            "teachers": [tama, ani], "required_teachers_count": 2}
    r = api.post("/api/schedule/manual", json=body)
    assert r.status_code == 201, r.text
    assert r.json()["teachers"] == [{"id": tama, "name": "Mr Tama"}, {"id": ani, "name": "Ms Ani"}]

    sched = api.get("/api/schedule/SENIN").json()["schedule"]
    assert sched[0]["teachers"] == [{"id": tama, "name": "Mr Tama"}, {"id": ani, "name": "Ms Ani"}]  # urut nama

    assert api.post("/api/schedule/manual", json={**body, "teachers": [tama, 999]}).status_code == 400
    assert api.post("/api/schedule/manual", json={**body, "teachers": [tama, tama]}).status_code == 400
    assert api.post("/api/schedule/manual", json={**body, "teachers": ["Mr Tama"]}).status_code == 422
    api.delete(f"/api/teachers/{ani}", params={"force": True})
    r = api.post("/api/schedule/manual", json={**body, "teachers": [ani]})
    assert r.status_code == 400 and "dihapus" in r.json()["detail"]


@integration
def test_manual_conflict_still_reported_by_id(api):
    tama = add_teacher(api, "Mr Tama")
    base = {"day": "SENIN", "class_name": "1A", "time_slot": "07:00-08:00", "teachers": [tama]}
    assert api.post("/api/schedule/manual", json={**base, "school_name": "SD A"}).status_code == 201
    r = api.post("/api/schedule/manual", json={**base, "school_name": "SD B", "time_slot": "08:10-09:00"})
    assert r.status_code == 409 and r.json()["problems"][0]["teacher"] == "Mr Tama"


@integration
def test_generate_with_ids_and_priority(api):
    tama, ani = add_teacher(api, "Mr Tama"), add_teacher(api, "Ms Ani")
    payload = {"available_teachers": [tama, ani], "teacher_priority": {str(ani): 5, str(tama): 1},
               "day": "SENIN", "schools": sessions_payload(("07:00-08:00", "1A", 1))}
    r = api.post("/api/schedule/generate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "SUCCESS" and body["saved_to_db"] is True
    assert body["assigned_schedule"][0]["assigned_teachers"] == [{"id": ani, "name": "Ms Ani"}]
    saved = api.get("/api/schedule/SENIN").json()["schedule"]
    assert saved[0]["teachers"] == [{"id": ani, "name": "Ms Ani"}]


@integration
def test_generate_rejects_names_unknown_and_duplicate_ids(api):
    tama = add_teacher(api, "Mr Tama")
    base = {"day": "SENIN", "schools": sessions_payload(("07:00-08:00", "1A", 1))}
    assert api.post("/api/schedule/generate", json={**base, "available_teachers": ["Mr Tama"]}).status_code == 422
    r = api.post("/api/schedule/generate", json={**base, "available_teachers": [tama, 999]})
    assert r.status_code == 400 and "999" in r.json()["detail"]
    r = api.post("/api/schedule/generate",
                 json={**base, "available_teachers": [tama, tama], "teacher_priority": {"999": 4}})
    assert r.status_code == 200 and r.json()["status"] == "SUCCESS"
    assert any("999" in w for w in r.json()["warnings"])


@integration
def test_generate_multi_respects_availability_by_id(api):
    tama, ani = add_teacher(api, "Mr Tama"), add_teacher(api, "Ms Ani")
    api.post("/api/teachers/availability",
             json=[{"teacher_id": ani, "day": "SENIN", "ranges": [["12:00", "15:00"]]}])
    payload = {"available_teachers": [tama, ani], "days": [
        {"day": "SENIN", "schools": sessions_payload(("07:00-08:00", "1A", 1))}]}
    r = api.post("/api/schedule/generate-multi", json=payload)
    assert r.status_code == 200, r.text
    assert r.json()["assigned_schedule"][0]["assigned_teachers"] == [{"id": tama, "name": "Mr Tama"}]


@integration
def test_patch_session_teachers_by_id(api):
    tama, ani = add_teacher(api, "Mr Tama"), add_teacher(api, "Ms Ani")
    r = api.post("/api/schedule/manual", json={"day": "SENIN", "school_name": "SD A", "class_name": "1A",
                                               "time_slot": "07:00-08:00", "teachers": [tama]})
    sid = r.json()["session_id"]
    r = api.patch(f"/api/sessions/{sid}", json={"teachers": [ani]})
    assert r.status_code == 200, r.text
    assert r.json()["teachers"] == [{"id": ani, "name": "Ms Ani"}]
    assert api.patch(f"/api/sessions/{sid}", json={"teachers": ["Ms Ani"]}).status_code == 422
    assert api.patch(f"/api/sessions/{sid}", json={"teachers": [999]}).status_code == 400
    assert api.get("/api/workload/SENIN").json()  # beban ikut dibangun ulang
