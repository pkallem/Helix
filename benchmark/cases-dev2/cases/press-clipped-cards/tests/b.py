def test_dateline(make_site):
    site = make_site()
    html = site.html(site.pages[0], "dateline")
    assert html == "<p>9 Mar - THE HARBOUR REOPENS AFTER A LONG WINTER OF REPAIRS</p>"
