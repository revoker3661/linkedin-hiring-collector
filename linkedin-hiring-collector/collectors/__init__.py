__all__ = [
    "VoyagerCollector",
    "ApifyCollector",
    "PlaywrightCollector",
]


def __getattr__(name):
    """Load collectors lazily so optional dependencies stay independent."""
    if name == "VoyagerCollector":
        from .voyager_collector import VoyagerCollector

        return VoyagerCollector
    if name == "ApifyCollector":
        from .apify_collector import ApifyCollector

        return ApifyCollector
    if name == "PlaywrightCollector":
        from .playwright_collector import PlaywrightCollector

        return PlaywrightCollector
    raise AttributeError(name)
