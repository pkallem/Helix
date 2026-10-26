def test_links(make_site):
    for url in ("https://news.example", "https://news.example//"):
        site = make_site(base_url=url)
        assert site.config["base_url"] == "https://news.example/"
        assert site.link(site.pages[0]) == "https://news.example/harbour.html"
