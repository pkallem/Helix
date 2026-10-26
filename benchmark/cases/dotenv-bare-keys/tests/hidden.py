import dotenv
from dotenv.template import missing_keys


def test_template_with_only_bare_names(tmp_path):
    (tmp_path / ".env.example").write_text("API_KEY\nSECRET\n")
    (tmp_path / ".env").write_text("SECRET=x\n")
    assert missing_keys(tmp_path / ".env", tmp_path / ".env.example") == ["API_KEY"]
    assert dotenv.dotenv_values(tmp_path / ".env.example") == {}
