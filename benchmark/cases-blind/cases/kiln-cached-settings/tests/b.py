from kiln.main import build


class Site:
    def __init__(self):
        self.out = []

    def do_pages(self, config):
        self.out.append((config["out"], config["name"]))


def test_settings_of_one_run(tmp_path):
    path = tmp_path / "kiln.ini"
    path.write_text("[kiln]\nname = garden\nout = public\n")
    site = Site()
    build(site, path, "pages", ["out=preview", "name=a=b"])
    build(site, path, "pages")
    assert site.out == [("preview", "a=b"), ("public", "garden")]
