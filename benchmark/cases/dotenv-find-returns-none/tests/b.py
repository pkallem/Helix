from dotenv.project import project_root


def test_project_root(tmp_path, monkeypatch):
    (tmp_path / "a" / "b").mkdir(parents=True)
    (tmp_path / ".marker").write_text("")
    monkeypatch.chdir(tmp_path / "a" / "b")
    assert project_root(".marker") == str(tmp_path)


def test_no_project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert project_root(".surely-not-there") == ""
