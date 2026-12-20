from application.live_schedule_use_cases import LiveScheduleUseCases


def test_split_shift_teachers_are_recognised():
    allows = LiveScheduleUseCases._allows_split_shift
    for name in ("Josep", "Noëlle", "Judit", "Cristina", "Josep Garcia"):
        assert allows(name)
    for name in ("Eli", "Inno", "Núria", ""):
        assert not allows(name)
