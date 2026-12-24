from app.job_search_cache import build_search_cache_key, clear_search_cache, get_cached_search, set_cached_search


def test_job_search_cache_roundtrip():
    clear_search_cache()
    key = build_search_cache_key(keyword="前端工程师", limit=10, source="zizai")
    jobs = [{"id": "j1", "title": "前端"}]
    set_cached_search(key, jobs, ["warn"], ttl_seconds=300)
    cached = get_cached_search(key, ttl_seconds=300)
    assert cached is not None
    assert cached[0][0]["id"] == "j1"
    assert cached[1] == ["warn"]
