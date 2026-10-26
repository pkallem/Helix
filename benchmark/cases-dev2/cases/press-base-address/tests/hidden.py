from pressroom.robots import robots_txt


def test_either_way_of_writing_the_address(make_site):
    for url in ("https://news.example/daily", "https://news.example/daily/"):
        site = make_site(base_url=url)
        assert "Sitemap: https://news.example/daily/sitemap.xml\n" in robots_txt(site)
        assert site.link(site.pages[0]) == "https://news.example/daily/harbour.html"
