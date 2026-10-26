from pressroom.render import fill


def test_page(make_site):
    site = make_site(title="Gazette")
    html = site.html(site.pages[0])
    assert "<time>09 March 2026</time>" in html and html.endswith("Boats are back.")


def test_link(make_site):
    site = make_site()
    assert site.link(site.pages[0]) == "https://news.example/harbour.html"


def test_filters_chain():
    assert fill("{{ a|upper }}-{{ a }}", {"a": "x"}) == "X-x"
