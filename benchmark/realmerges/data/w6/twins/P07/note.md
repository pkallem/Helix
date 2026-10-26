**b** caches the tags for each base name.

**a** adds `content_tags_from_filename`, which removes the encoding tags in place from the set that `tags_from_filename` returned.

**Compatible because** b returns a copy of the cached set, so each caller has its own set and may change it.
