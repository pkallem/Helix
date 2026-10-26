import io

import dotenv


def test_bare_keys_are_left_out():
    values = dotenv.dotenv_values(stream=io.StringIO("A\nB=\nC=1\nexport D\n"))
    assert values == {"B": "", "C": "1"}
