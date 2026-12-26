"""Process-local publication barrier for the desktop Chroma backend."""

from collections import OrderedDict
from contextlib import contextmanager
from threading import RLock
from uuid import uuid4

from .tokenization import VERSION

LOCK = RLock()
_CACHE = OrderedDict()
STAGING = "ja-staging-"


def invalidate(collection):
    with LOCK:
        _CACHE.pop(str(collection.id), None)


def index_for(collection):
    from .sparse import snapshot

    with LOCK:
        key = str(collection.id)
        cached = _CACHE.get(key)
        if cached is None or cached[0] != VERSION:
            cached = VERSION, snapshot(collection)
            _CACHE[key] = cached
            if len(_CACHE) > 24:
                _CACHE.popitem(last=False)
        _CACHE.move_to_end(key)
        return cached[1]


@contextmanager
def publication(store, name, rebuild):
    """Build away from live traffic. Never remove the old index on embedding failure."""
    if not rebuild or not hasattr(store, "publish"):
        if rebuild:
            store.reset_collection(name)
        yield name
        return
    stage = STAGING + uuid4().hex
    try:
        yield stage
        store.publish(stage, name)
    except BaseException:
        store.reset_collection(stage)
        raise
