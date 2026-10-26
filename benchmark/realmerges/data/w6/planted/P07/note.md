**b** caches the tags for each base name with `lru_cache`. Names such as `__init__.py` occur many times in a repository. The returned set is now the cached object, shared by all callers.

**a** adds `content_tags_from_filename`, which takes the set from `tags_from_filename` and removes `text` and `binary` from it in place. That is fine as long as each call returns a new set.

**Together** a's function changes the cached set: after it was called once for `page.html`, `tags_from_filename('page.html')` no longer contains `text`. The first result is right, later ones of another function are wrong.

**In practice:** a cache around a function that returns a mutable object is a usual speed-up, and correct for all callers that exist at that time.
