from pressroom.filters import apply


def test_card(make_site):
    site = make_site()
    html = site.html(site.pages[0], "card")
    assert html == '<a href="https://news.example/harbour.html">The harbour reopens aft…</a>'


def test_short_titles_stay():
    assert apply("short", "Boats") == "Boats"
