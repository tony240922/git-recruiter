from datetime import date

from app.integrations.github.search_query import Shard, build_user_query, initial_shards, split_shard


def test_build_query_basic():
    q = build_user_query(Shard("San Francisco"), "Python")
    assert q == 'type:user location:"San Francisco" language:Python'


def test_build_query_filters_and_dates():
    q = build_user_query(Shard("Texas", "2015-01-01", "2020-01-01"), "C++", min_followers=5, min_repos=3,
                         max_created="2018-01-01")
    assert "followers:>=5" in q and "repos:>=3" in q
    assert "created:2015-01-01..2018-01-01" in q
    assert 'language:C++' in q


def test_language_any_and_no_location():
    assert build_user_query(Shard(""), "any") == "type:user"


def test_split_shard_halves_range():
    a, b = split_shard(Shard("India", "2010-01-01", "2010-01-31"))
    assert a.created_from == "2010-01-01" and b.created_to == "2010-01-31"
    assert a.created_to < b.created_from


def test_split_shard_open_range_and_minimum():
    parts = split_shard(Shard("India"), today=date(2026, 1, 1))
    assert len(parts) == 2 and parts[0].created_from == "2008-01-01"
    assert split_shard(Shard("x", "2020-01-01", "2020-01-02")) == [Shard("x", "2020-01-01", "2020-01-02")]


def test_initial_shards_dedupes():
    assert [s.location for s in initial_shards(["USA", "usa", "Texas"])] == ["USA", "Texas"]


def test_shard_roundtrip():
    s = Shard("Pune", "2011-01-01", None)
    assert Shard.from_dict(s.to_dict()) == s


def test_name_is_matched_against_the_profile_name():
    assert build_user_query(Shard("Texas"), "Python", name="Jack Doan") == 'type:user "Jack Doan" in:name location:Texas language:Python'
    assert build_user_query(Shard(""), None, name="Martin") == "type:user Martin in:name"
    assert "in:name" not in build_user_query(Shard(""), None, name="  ")
