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


def test_filters_a_person_can_loosen():
    from app.integrations.github.search_query import narrowing_filters

    p = {"name": " henry ", "min_followers": 100, "min_repos": 100, "language": "Python", "region": "", "country": "US"}
    assert narrowing_filters(p, "United States") == [
        ("name", 'Name "henry"'), ("min_followers", "Min followers 100"), ("min_repos", "Min public repos 100"),
        ("language", "Language Python"), ("country", "Location United States")]
    assert narrowing_filters({"language": "Any", "region": "Austin"}, "United States") == [("region", "Location Austin")]
    assert narrowing_filters({}, None) == []


def test_empty_search_message_names_the_filter_to_loosen():
    from app.integrations.github.search_query import empty_search_message, max_created_for

    msg = empty_search_message([('Name "henry"', 0), ("Min followers 100", 2), ("Min public repos 100", 0)], "United States")
    assert msg.startswith("No GitHub user matches all your filters. Loosen Min followers 100 first")
    assert "without Min followers 100: 2" in msg and "Min public repos" not in msg  # zero counts are not listed
    assert "even with any one of them left out" in empty_search_message([("Min followers 100", 0)], "United States")
    assert "Check the spelling" in empty_search_message([], "Austn")
    assert max_created_for(2, date(2026, 11, 30)) == "2024-11-30" and max_created_for(0) is None
