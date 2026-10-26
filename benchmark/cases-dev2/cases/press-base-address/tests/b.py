from pressroom.robots import robots_txt


def test_robots(make_site):
    assert robots_txt(make_site()) == "User-agent: *\nAllow: /\nSitemap: https://news.example/sitemap.xml\n"
