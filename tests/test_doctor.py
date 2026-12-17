from proeditorx import doctor


def test_python_check_passes():
    ok, _, _ = doctor.check_python()
    assert ok


def test_run_returns_int(capsys):
    assert doctor.run() in (0, 1)
    assert "checks passed" in capsys.readouterr().out
