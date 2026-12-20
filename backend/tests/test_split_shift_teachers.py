from services.split_shift import split_shift_teacher_names


def test_split_shift_names_come_from_the_teacher_flag():
    teachers = [
        {"name": "Josep", "split_shift": True},
        {"name": "Noëlle", "split_shift": "Sí"},
        {"name": "Eli", "split_shift": False},
        {"name": "Inno"},
    ]
    assert split_shift_teacher_names(teachers) == {"josep", "noëlle"}


def test_split_shift_empty():
    assert split_shift_teacher_names([]) == set()
    assert split_shift_teacher_names(None) == set()


def test_split_shift_flag_round_trips_through_the_api():
    from fastapi.testclient import TestClient

    from backend.bootstrap import reset_dependencies
    from backend.main import app

    reset_dependencies()
    client = TestClient(app)
    assert client.post("/academic-data/teachers", json={"name": "ZZ Josep", "split_shift": True}).status_code == 200
    assert client.post("/academic-data/teachers", json={"name": "ZZ Eli"}).status_code == 200
    flags = {t["name"]: t.get("split_shift") for t in client.get("/academic-data/teachers").json()}
    assert flags["ZZ Josep"] is True and flags["ZZ Eli"] is False
    assert client.patch("/academic-data/teachers/ZZ Eli", json={"split_shift": True}).status_code == 200
    flags = {t["name"]: t.get("split_shift") for t in client.get("/academic-data/teachers").json()}
    assert flags["ZZ Eli"] is True
    client.delete("/academic-data/teachers/ZZ Josep")
    client.delete("/academic-data/teachers/ZZ Eli")
