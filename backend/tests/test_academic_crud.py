from __future__ import annotations

from backend.bootstrap import reset_dependencies
from backend.dependencies import (
    get_academic_data_repo,
    get_live_schedule_use_cases,
    get_proposal_store,
    get_requirement_repo,
    get_scheduler_use_cases,
)
from backend.main import app
from backend.scheduler_engine.models.teaching_requirement import TeachingRequirement
from fastapi.testclient import TestClient


def test_create_assignment_and_sessions_and_generate():
    reset_dependencies()
    repo = get_academic_data_repo()

    # create entities
    repo.apply_snapshot({
        "teachers": [{"name": "T1"}],
        "groups": [{"name": "G1"}],
        "subjects": [{"name": "S1"}],
    })

    # create canonical assignment 5h per week allowed 2.5 -> should produce 2 sessions
    repo.create_or_update_canonical_assignment({
        "teacher": "T1",
        "subject": "S1",
        "group": "G1",
        "weekly_hours": 5.0,
        "allowed_session_lengths": [2.5],
    })

    sessions = repo.active_teaching_assignments()
    assert len(sessions) == 2
    assert sum(s.get("weekly_hours", 0) for s in sessions) == 5.0

    # ensure scheduler picks academic data
    use_cases = get_scheduler_use_cases()
    body = use_cases.generate_proposals([])
    assert body["statistics"]["source"] == "academic_workbook"


def test_assignment_update_and_session_lengths_survive_dependency_reset(monkeypatch, tmp_path):
    monkeypatch.setenv("EMAD_ACADEMIC_DATA_FILE", str(tmp_path / "academic_data.json"))
    reset_dependencies()
    repo = get_academic_data_repo()
    repo.create_teacher({"name": "Ada"})
    repo.create_group({"name": "1r APGI"})
    assignment_id = repo.create_canonical_assignment({
        "teacher": "Ada",
        "subject": "Fonaments",
        "group": "1r APGI",
        "weekly_hours": 3.0,
    })

    response = TestClient(app).patch(
        f"/academic-data/assignments/{assignment_id}",
        json={
            "teacher": "Ada",
            "subject": "Fonaments",
            "group": "1r APGI",
            "weekly_hours": 3.0,
            "allowed_session_lengths": [1.5, 1.5],
        },
    )

    assert response.status_code == 200
    reset_dependencies()
    restored = get_academic_data_repo()
    [assignment] = restored.active_canonical_assignments()
    sessions = restored.active_teaching_assignments()
    assert assignment["allowed_session_lengths"] == [1.5, 1.5]
    assert [session["weekly_hours"] for session in sessions] == [1.5, 1.5]


def test_clear_active_schedule_preserves_academic_data():
    reset_dependencies()
    repo = get_academic_data_repo()
    repo.apply_snapshot({
        "teachers": [{"name": "Ada"}],
        "groups": [{"name": "1A"}],
        "subjects": [{"name": "Disseny"}],
    })
    repo.create_canonical_assignment({
        "teacher": "Ada",
        "subject": "Disseny",
        "group": "1A",
        "weekly_hours": 2.0,
    })
    get_live_schedule_use_cases().load([{
        "id": 1,
        "teacher": "Ada",
        "subject": "Disseny",
        "group": "1A",
        "room": "A-01",
        "day": "Dilluns",
        "start": "8:00",
        "duration": 1,
    }])

    response = TestClient(app).post("/scheduler/clear-active")

    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert get_live_schedule_use_cases().state()["activities"] == []
    assert repo.summary()["teachers"] == 1
    assert repo.summary()["groups"] == 1
    assert repo.summary()["subjects"] == 1
    assert repo.summary()["teaching_assignments"] == 1


def test_clear_all_removes_schedule_academic_data_and_requirements():
    reset_dependencies()
    repo = get_academic_data_repo()
    repo.apply_snapshot({
        "teachers": [{"name": "Ada"}],
        "groups": [{"name": "1A"}],
        "subjects": [{"name": "Disseny"}],
        "rooms": [{"name": "A-01"}],
        "teacher_restrictions": [{"teacher": "Ada"}],
        "group_restrictions": [{"group": "1A"}],
    })
    repo.create_canonical_assignment({
        "teacher": "Ada",
        "subject": "Disseny",
        "group": "1A",
        "weekly_hours": 2.0,
    })
    get_requirement_repo().create(TeachingRequirement(
        id="legacy-requirement",
        group_id="1A",
        subject_id="Disseny",
        teacher_id="Ada",
        weekly_hours=1.0,
        min_days=1,
        max_days=1,
        min_block_duration=0.5,
        max_consecutive_hours=1.0,
        allow_half_hour_blocks=False,
    ))
    get_live_schedule_use_cases().load([{
        "id": 1,
        "teacher": "Ada",
        "subject": "Disseny",
        "group": "1A",
        "room": "A-01",
        "day": "Dilluns",
        "start": "8:00",
        "duration": 1,
    }])
    get_proposal_store()["old-proposal"] = object()

    response = TestClient(app).delete("/academic-data/clear-all")

    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert repo.summary()["teaching_assignments"] == 0
    assert get_requirement_repo().list() == []
    assert get_live_schedule_use_cases().state()["activities"] == []
    assert get_proposal_store() == {}


def test_change_assignment_teacher_updates_sessions():
    reset_dependencies()
    repo = get_academic_data_repo()

    repo.apply_snapshot({
        "teachers": [{"name": "Old"}, {"name": "New"}],
        "groups": [{"name": "G1"}],
        "subjects": [{"name": "S1"}],
    })

    repo.create_or_update_canonical_assignment({
        "teacher": "Old",
        "subject": "S1",
        "group": "G1",
        "weekly_hours": 6.0,
        "allowed_session_lengths": [3.0],
    })

    # change teacher by updating canonical assignment
    repo.create_or_update_canonical_assignment({
        "teacher": "New",
        "subject": "S1",
        "group": "G1",
        "weekly_hours": 6.0,
        "allowed_session_lengths": [3.0],
    })

    sessions = repo.active_teaching_assignments()
    assert all(s["teacher"] == "New" for s in sessions)


def test_subject_list_includes_names_from_existing_assignments():
    reset_dependencies()
    repo = get_academic_data_repo()
    repo.apply_snapshot({"teachers": [{"name": "T1"}], "groups": [{"name": "G1"}]})
    repo.create_or_update_canonical_assignment({
        "teacher": "T1",
        "subject": "Assignatura existent",
        "group": "G1",
        "weekly_hours": 2.0,
    })

    response = TestClient(app).get("/academic-data/subjects")

    assert response.status_code == 200
    assert any(item["name"] == "Assignatura existent" for item in response.json())


def test_renaming_subject_from_assignment_list_creates_catalog_entry_and_updates_assignment():
    reset_dependencies()
    repo = get_academic_data_repo()
    repo.apply_snapshot({"teachers": [{"name": "T1"}], "groups": [{"name": "Comú"}]})
    assignment_id = repo.create_canonical_assignment({
        "teacher": "T1",
        "subject": "Màrqueting",
        "group": "Comú",
        "weekly_hours": 2.0,
    })

    response = TestClient(app).patch(
        "/academic-data/subjects/M%C3%A0rqueting",
        json={"name": "Màrqueting 2Q"},
    )

    assert response.status_code == 200
    assert any(subject["name"] == "Màrqueting 2Q" for subject in repo.list_subjects())
    assignment = next(item for item in repo.active_canonical_assignments() if item["id"] == assignment_id)
    assert assignment["subject"] == "Màrqueting 2Q"


def test_create_assignment_registers_missing_subject_catalog_entry():
    reset_dependencies()
    repo = get_academic_data_repo()
    repo.apply_snapshot({"teachers": [{"name": "T1"}], "groups": [{"name": "G1"}]})

    response = TestClient(app).post(
        "/academic-data/assignments",
        json={"teacher": "T1", "subject": "Nova assignatura", "group": "G1", "weekly_hours": 2},
    )

    assert response.status_code == 200
    assert any(item["name"] == "Nova assignatura" for item in repo.list_subjects())


def test_teachers_list_reports_the_groups_each_teacher_tutors():
    """A la fitxa del professor hi ha de constar de quins grups és tutor/a
    (la dada viu al grup; això només la resumeix)."""
    reset_dependencies()
    repo = get_academic_data_repo()
    repo.apply_snapshot({
        "teachers": [{"name": "Jordi"}, {"name": "Eli"}],
        "groups": [{"name": "2n COM", "tutor": "Jordi"}, {"name": "1r COM", "tutor": "Eli"}],
    })

    teachers = {item["name"]: item for item in TestClient(app).get("/academic-data/teachers").json()}

    assert teachers["Jordi"]["tutor_of"] == "2n COM"
    assert teachers["Eli"]["tutor_of"] == "1r COM"


def test_teachers_max_days_is_saved_in_the_teacher_restriction():
    """El "Màxim de dies de classe per setmana" del professor s'ha de poder
    desar des de la fitxa del professor i quedar guardat com a restricció."""
    reset_dependencies()
    repo = get_academic_data_repo()
    repo.apply_snapshot({"teachers": [{"name": "Jordi"}], "groups": [{"name": "2n COM"}]})
    client = TestClient(app)

    response = client.patch("/academic-data/teachers/Jordi", json={"max_days": 4})

    assert response.status_code == 200
    restriction = next(r for r in repo.list_teacher_restrictions() if r["teacher"] == "Jordi")
    assert restriction["max_days"] == 4
    listed = {item["name"]: item for item in client.get("/academic-data/teachers").json()}
    assert listed["Jordi"]["max_days"] == 4


def test_clearing_teacher_max_days_keeps_the_other_restrictions():
    """Buidar el màxim de dies (0) l'ha de treure sense esborrar la resta de
    restriccions del professor (franges, sense buits...)."""
    reset_dependencies()
    repo = get_academic_data_repo()
    repo.apply_snapshot({"teachers": [{"name": "Jordi"}], "groups": [{"name": "2n COM"}]})
    repo.upsert_teacher_restriction({
        "teacher": "Jordi",
        "max_days": 4,
        "no_gaps": True,
        "unavailable_slots": ["Dilluns 8:00"],
    })

    response = TestClient(app).patch("/academic-data/teachers/Jordi", json={"max_days": 0})

    assert response.status_code == 200
    restriction = next(r for r in repo.list_teacher_restrictions() if r["teacher"] == "Jordi")
    assert not restriction.get("max_days")
    assert restriction["no_gaps"] is True
    assert restriction["unavailable_slots"] == ["Dilluns 8:00"]
