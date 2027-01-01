class PreparedText(dict):
    """Opaque prepared-text handle.

    Behaves like the plain dict the public API has always returned, while
    keeping per-prepared caches on the object so they are released with it.
    """

    __slots__ = ('_lineTextCache', '_lineTextCacheGeneration')
