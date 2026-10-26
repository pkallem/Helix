from pressroom.render import fill


def test_card_and_dateline(make_site):
    site = make_site()
    page = site.pages[0]
    assert "The harbour reopens aft…" in site.html(page, "card")
    assert "<p>9 Mar - " in site.html(page, "dateline")


def test_one_template(make_site):
    meta = make_site().pages[0].meta
    assert fill("{{ date|short }}: {{ title|short }}", meta) == "9 Mar: The harbour reopens aft…"
