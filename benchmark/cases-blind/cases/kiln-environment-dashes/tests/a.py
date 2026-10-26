from kiln.config import load


def test_environment(tmp_path, monkeypatch):
    path = tmp_path / "kiln.ini"
    path.write_text("[kiln]\njobs = 4\ntheme = dark\n")
    monkeypatch.setenv("KILN_JOBS", "8")
    monkeypatch.setenv("KILN_THEME", "light")
    monkeypatch.setenv("KILN_OTHER", "x")
    assert load(path) == {"name": "project", "jobs": "8", "out": "dist", "theme": "light"}
