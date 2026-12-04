from app.storage.cache import CachedFiling, SourceCache


def test_responses_expire(tmp_path):
    cache = SourceCache(tmp_path / "cache.sqlite")
    cache.put_response("u", b"body", now=1000)
    assert cache.get_response("u", max_age_s=60, now=1059) == b"body"
    assert cache.get_response("u", max_age_s=60, now=1061) is None
    assert cache.get_response("other", max_age_s=60, now=1000) is None


def test_filings_round_trip_in_a_path_with_spaces_and_dash(tmp_path):
    path = tmp_path / "n8n automations" / "FinScout \u2014 data" / "cache.sqlite"
    filing = CachedFiling(meta="{}", content=b"<html/>" * 100, parsed="[]", parser_version=1)
    SourceCache(path).put_filing("a-1", filing)
    assert SourceCache(path).get_filing("a-1") == filing
    assert SourceCache(path).get_filing("a-2") is None
