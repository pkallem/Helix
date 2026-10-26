from identify import identify


def test_encoding_is_left_out():
    assert identify.content_tags_from_filename('setup.py') == {'python'}
    assert identify.content_tags_from_filename('a/b.JPG') == {'image', 'jpeg'}


def test_without_encoding():
    assert identify.content_tags_from_filename('f.plist') == {'plist'}
    assert identify.content_tags_from_filename('unknown') == set()


def test_all_tags_of_the_same_file():
    assert identify.content_tags_from_filename('page.html') == {'html'}
    assert identify.tags_from_filename('page.html') == {'html', 'text'}
