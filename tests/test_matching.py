from datetime import datetime

from app.integrations.github.parsing import parse_profile
from app.services.matching import QUALIFIED, REJECTED, REVIEW, Criteria, qualify
from tests.conftest import user_node

NOW = datetime(2026, 11, 25)


def crit(**kw):
    base = {"country": "US", "language": "Python", "role": "All", "activity_days": 90}
    base.update(kw)
    return Criteria.from_params(base)


def q(node_or_profile, **kw):
    p = node_or_profile if not isinstance(node_or_profile, dict) else parse_profile(node_or_profile)
    return qualify(p, crit(**kw), NOW)


def test_default_match():
    r = q(user_node(2))
    assert r.outcome == QUALIFIED, r.criteria
    assert r.criteria == {"location": "pass", "language": "pass", "activity": "pass"}
    assert r.evidence["relevant_repos"] == 1 and r.evidence["experience"] == "unknown"


def test_country_mismatch_is_a_fail_not_unknown():
    r = q(user_node(2), country="IN")
    assert r.outcome == REJECTED and r.failed == ["location"]
    assert q(user_node(2, location="Toronto, Canada")).criteria["location"] == "fail"


def test_missing_information_is_unknown_and_goes_to_review():
    r = q(user_node(2, location=None))
    assert r.outcome == REVIEW and r.unknown == ["location"]
    assert q(user_node(2, location="Remote")).outcome == REVIEW
    # no public repositories: the language cannot be judged
    r = q(user_node(2, topRepos={"nodes": []}))
    assert r.criteria["language"] == "unknown" and r.outcome == REVIEW
    # a failing criterion wins over an unknown one
    assert q(user_node(2, location=None), company="Globex").outcome == REJECTED


def test_any_country_does_not_filter_location():
    r = q(user_node(2, location="Pune, India"), country="ANY")
    assert "location" not in r.criteria and r.outcome == QUALIFIED


def test_inactive():
    node = user_node(2, contributionsCollection={}, topRepos={"nodes": [{"name": "a", "url": "u", "pushedAt": "2024-01-01T00:00:00Z",
                     "primaryLanguage": {"name": "Python"}, "languages": {"nodes": [{"name": "Python"}]}, "repositoryTopics": {"nodes": []}}]})
    assert q(node).failed == ["activity"]
    assert q(node, activity_days=0).outcome == QUALIFIED


def test_role_keywords_company():
    p = parse_profile(user_node(2))
    assert q(p, role="Backend").outcome == QUALIFIED
    assert q(p, role="Mobile").failed == ["role"]
    assert q(p, keywords="fastapi, api").outcome == QUALIFIED
    assert q(p, keywords="rust").failed == ["keywords"]
    assert q(p, company="acme").outcome == QUALIFIED
    assert q(p, company="Globex").failed == ["company"]
    assert q(user_node(2, company=None), company="acme").unknown == ["company"]
    # nothing to judge a role on (no bio, no repos) -> unknown, not a fail
    assert q(user_node(2, bio=None, topRepos={"nodes": []}), role="Mobile", language="any").unknown == ["role"]


def test_short_role_terms_need_word_boundary():
    # "ai" must not match inside "maintainer"
    p = parse_profile(user_node(2, bio="Open source maintainer", topRepos={"nodes": []}))
    assert "role" in q(p, role="Machine learning / AI", activity_days=0, language="any").failed


def test_profile_thresholds_are_checked_after_fetch():
    # network search has no search query to pre-filter these
    assert q(user_node(2), min_followers=50).failed == ["followers"]
    assert q(user_node(2), min_repos=3).outcome == QUALIFIED
    assert q(user_node(2), min_account_years=5).outcome == QUALIFIED
    assert q(user_node(2, createdAt="2025-06-01T00:00:00Z"), min_account_years=5).failed == ["account_age"]


def test_contact_requirements():
    assert q(user_node(1), require_email=True).failed == ["email"]
    assert q(user_node(2), require_email=True).outcome == QUALIFIED
    assert q(user_node(1), hireable_only=True).failed == ["hireable"]


def test_activity_is_unknown_without_contribution_counts():
    # without a token GitHub gives no contribution counts: an old own-repo push does not prove inactivity
    old = {"nodes": [{"name": "a", "url": "u", "pushedAt": "2024-01-01T00:00:00Z", "primaryLanguage": {"name": "Python"},
                      "languages": {"nodes": [{"name": "Python"}]}, "repositoryTopics": {"nodes": []}}]}
    assert q(user_node(2, contributionsCollection=None, topRepos=old)).criteria["activity"] == "unknown"
    assert q(user_node(2, contributionsCollection=None)).criteria["activity"] == "pass"  # a recent push still counts


def test_match_score_ranks_strong_reachable_profiles_higher():
    from app.integrations.github.parsing import parse_profile

    weak = q(user_node(1, followers={"totalCount": 0}, websiteUrl=None, socialAccounts={"nodes": []},
                       contributionsCollection={"totalCommitContributions": 1}))
    strong = q(user_node(2, followers={"totalCount": 900}, isHireable=True,
                         contributionsCollection={"totalCommitContributions": 400}))
    assert 0 <= weak.evidence["score"] < strong.evidence["score"] <= 100
    assert strong.evidence["score"] >= 60
    # the score only ranks; it never rejects anyone
    assert weak.outcome == QUALIFIED
    assert parse_profile(user_node(2))  # sanity: the same nodes parse


def test_no_match_message_lists_the_most_failed_criteria():
    from app.services.matching import no_match_message

    msg = no_match_message(40, {"location": 30, "activity": 12, "language": 2, "followers": 1})
    assert msg == ("Checked 40 profiles; none qualified. Most often not met: Location (30), Recent public activity (12), "
                   "Language (2). Loosen those filters.")
    assert "already one of your candidates" in no_match_message(5, {}, known=5)
