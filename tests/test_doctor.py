from proeditorx import doctor


def test_python_check_passes():
    ok, _, _ = doctor.check_python()
    assert ok


def test_run_returns_int(capsys):
    assert doctor.run() in (0, 1)
    assert "checks passed" in capsys.readouterr().out


def test_nvidia_lib_dirs_finds_pip_layout(tmp_path, monkeypatch):
    import importlib.util
    import sys
    from types import SimpleNamespace

    from proeditorx import cudalibs

    sub = "bin" if sys.platform == "win32" else "lib"
    (tmp_path / "nvidia" / "cublas" / sub).mkdir(parents=True)
    (tmp_path / "nvidia" / "cudnn" / sub).mkdir(parents=True)
    fake = SimpleNamespace(submodule_search_locations=[str(tmp_path / "nvidia")])
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: fake if name == "nvidia" else None)
    names = [d.parent.name for d in cudalibs.nvidia_lib_dirs()]
    assert names == ["cublas", "cudnn"]
