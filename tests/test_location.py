from app.services.location import location_verdict, normalize_location, search_terms_for


def location_matches(raw, country, region):
    return location_verdict(raw, country, region) == "pass"


def test_us_variants():
    assert normalize_location("Austin, TX") == ("US", "Texas")
    assert normalize_location("SF Bay Area") == ("US", "California")
    assert normalize_location("Seattle, WA, USA") == ("US", "Washington")
    assert normalize_location("Indianapolis, IN") == ("US", "Indiana")
    assert normalize_location("Washington, DC") == ("US", "District of Columbia")


def test_india_variants():
    assert normalize_location("Bengaluru, India") == ("IN", "Karnataka")
    assert normalize_location("Pune") == ("IN", "Maharashtra")
    assert normalize_location("India") == ("IN", None)


def test_unknown_and_false_friends():
    assert normalize_location(None) == (None, None)
    assert normalize_location("Remote") == (None, None)
    assert normalize_location("South America") == (None, None)
    assert normalize_location("Toronto, Canada") == (None, None)


def test_location_matches_region_and_abbreviation():
    assert location_matches("Austin, TX", "US", "Texas")
    assert location_matches("Austin, TX", "US", "tx")
    assert location_matches("Austin, TX", "US", "Austin")
    assert not location_matches("Austin, TX", "IN", None)
    assert not location_matches("Denver, CO", "US", "Texas")
    assert location_matches("anything", None, None)


def test_search_terms():
    assert search_terms_for("US", "CA") == ["California"]
    assert search_terms_for("IN", "Pune") == ["Pune"]
    assert "India" in search_terms_for("IN", None)
    assert search_terms_for(None, None) == [""]


def test_location_verdict_separates_unknown_from_elsewhere():
    assert location_verdict(None, "US", None) == "unknown"
    assert location_verdict("", "US", None) == "unknown"
    assert location_verdict("Remote", "US", None) == "unknown"
    assert location_verdict("Earth", "US", None) == "unknown"
    assert location_verdict("Toronto, Canada", "US", None) == "fail"
    assert location_verdict("London", "US", None) == "fail"
    assert location_verdict("Pune, India", "US", None) == "fail"
    # US places that contain another country's name are still US
    assert location_verdict("Albuquerque, New Mexico", "US", None) == "pass"
    assert location_verdict("Paris, TX", "US", None) == "pass"
    # a different US state is a known mismatch; an unlisted town that names the region passes
    assert location_verdict("Denver, CO", "US", "Texas") == "fail"
    assert location_verdict("Plano", "US", "Plano") == "pass"
    assert location_verdict("Springfield", "US", "Texas") == "unknown"
    assert location_verdict("anything", None, None) == "pass"


def test_foreign_places_from_the_live_run_are_a_fail():
    # found as "unknown" (Needs review) in live search #4
    for raw in ("Tallinn, Estonia", "Barrie, ON", "Rio de Janeiro"):
        assert location_verdict(raw, "US", None) == "fail", raw
    for raw in ("Burnaby BC", "Calgary", "Québec", "中国北京", "東京", "Zürich", "São Paulo, Brasil", "Kigali, Rwanda",
                "Ho Chi Minh City", "Melbourne, Australia", "Lagos", "Holland"):
        assert location_verdict(raw, "US", None) == "fail", raw
    assert location_verdict("Toronto", "IN", None) == "fail"


def test_us_places_with_foreign_namesakes_stay_us():
    for raw in ("Paris, TX", "Athens, GA", "Ontario, CA", "Lima, OH", "Melbourne, FL", "Dublin, OH", "Holland, MI",
                "Moscow, ID", "Manchester, NH", "Albuquerque, New Mexico", "Rome, NY"):
        assert location_verdict(raw, "US", None) == "pass", raw


def test_still_unknown_when_the_profile_does_not_say():
    # no usable location, or names that are common in the US as well as abroad
    for raw in ("Yay Area!", "Remote", "Earth", "localhost", "Cambridge", "Jersey City", "Victoria"):
        assert location_verdict(raw, "US", None) == "unknown", raw
