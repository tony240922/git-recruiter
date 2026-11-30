from app.integrations.github.parsing import extract_contacts, parse_profile
from tests.conftest import user_node


def kinds(contacts):
    return {(c.kind, c.value, c.source) for c in contacts}


def test_parse_profile_core_fields():
    p = parse_profile(user_node(2))
    assert p.github_id == 1002 and p.login == "dev2" and p.company == "Acme"
    assert p.recent_contributions == 23
    assert p.languages[0] == "Python" and "fastapi" in p.skills
    assert p.last_active_at.year == 2026


def test_contacts_only_published_sources():
    p = parse_profile(user_node(2))
    k = kinds(p.contacts)
    assert ("email", "dev2@example.com", "github_profile") in k
    assert ("linkedin", "https://www.linkedin.com/in/dev2", "github_social") in k
    assert ("website", "https://dev2.example.com", "github_profile") in k
    assert not any(c.kind == "phone" for c in p.contacts)


def test_no_email_when_not_public():
    p = parse_profile(user_node(1))
    assert not any(c.kind == "email" for c in p.contacts)


def test_noreply_and_bio_email():
    node = user_node(3, email="3+dev@users.noreply.github.com", bio="Reach me: Hire.Me@Example.org. Call +1 555 123 4567")
    contacts = extract_contacts(node)
    emails = [c for c in contacts if c.kind == "email"]
    assert [e.value for e in emails] == ["hire.me@example.org"]
    assert emails[0].source == "github_bio" and emails[0].verification == "unverified"
    assert not any(c.kind == "phone" for c in contacts), "phones must never be harvested"


def test_resume_link_detection():
    node = user_node(4, websiteUrl="dev4.io/resume.pdf", socialAccounts={"nodes": []},
                     bio="CV: https://example.com/cv/dev4 and https://www.linkedin.com/in/dev-four")
    k = kinds(extract_contacts(node))
    assert ("resume_link", "https://dev4.io/resume.pdf", "github_profile") in k
    assert ("resume_link", "https://example.com/cv/dev4", "github_bio") in k
    assert ("linkedin", "https://www.linkedin.com/in/dev-four", "github_bio") in k


def test_invalid_nodes():
    assert parse_profile({}) is None
    assert parse_profile({"login": "x"}) is None


def _repo(name, stars=0, homepage=None, language="Python"):
    return {"name": name, "url": f"https://github.com/x/{name}", "description": f"{name} project", "homepageUrl": homepage,
            "stargazerCount": stars, "pushedAt": "2026-11-10T00:00:00Z", "primaryLanguage": {"name": language},
            "languages": {"nodes": [{"name": language}]}, "repositoryTopics": {"nodes": []}}


def test_portfolio_prefers_pinned_projects_and_the_website():
    node = user_node(2, pinnedItems={"nodes": [_repo("shop", 40, "https://shop.example.com"), _repo("cli", 3, "https://github.com/x/cli"), {}]})
    p = parse_profile(node)
    assert p.portfolio_url == "https://dev2.example.com" and p.portfolio_source == "pinned"
    assert [x["name"] for x in p.portfolio_projects] == ["shop", "cli"]
    assert p.portfolio_projects[0]["homepage"] == "https://shop.example.com"
    assert p.portfolio_projects[1]["homepage"] is None  # a GitHub link is not a live demo


def test_portfolio_without_pinned_items_uses_best_starred_repos_and_pages_site():
    node = user_node(5, websiteUrl="https://www.linkedin.com/in/dev5", bio="I build tools",
                     topRepos={"nodes": [_repo("a", 1), _repo("dev5.github.io", 0), _repo("b", 9), _repo("c", 4), _repo("d", 2)]})
    p = parse_profile(node)
    assert p.portfolio_url == "https://dev5.github.io"  # LinkedIn is not a portfolio; their GitHub Pages site is
    assert p.portfolio_source == "top" and [x["name"] for x in p.portfolio_projects] == ["b", "c", "d"]


def test_portfolio_link_can_come_from_the_bio_and_social_profiles_are_skipped():
    p = parse_profile(user_node(3, websiteUrl="https://twitter.com/dev3", bio="Work: https://jane.design and https://x.com/jane"))
    assert p.portfolio_url == "https://jane.design"
    assert parse_profile(user_node(3, websiteUrl=None, bio=None, topRepos={"nodes": []})).portfolio_url is None


def test_rest_profile_matches_the_graphql_one_where_rest_has_the_data():
    from app.integrations.github.parsing import rest_to_node
    from tests.conftest import rest_payload

    user, repos = rest_payload(user_node(2))
    repos.append({**repos[0], "name": "forked", "fork": True})
    p, g = parse_profile(rest_to_node(user, repos)), parse_profile(user_node(2))
    for attr in ("github_id", "login", "name", "location", "company", "website_url", "skills", "portfolio_url"):
        assert getattr(p, attr) == getattr(g, attr), attr
    assert p.languages == ["Python"] and g.languages == ["Python", "Shell"]  # REST: primary language only
    assert {c.kind for c in p.contacts} == {"email", "website"}  # social accounts (LinkedIn) need a token
    assert [r.name for r in p.repositories] == ["api2"]  # forks are not their work
    assert not p.contributions_known and p.recent_contributions == 0


def test_null_entries_from_github_do_not_crash_parsing():
    # GitHub can return null list entries (seen live: socialAccounts and, under load, every repository)
    node = user_node(2, socialAccounts={"nodes": [None, {"provider": "LINKEDIN", "url": "https://linkedin.com/in/x"}]},
                     topRepos={"nodes": [None, None]}, pinnedItems={"nodes": [None]})
    p = parse_profile(node)
    assert p is not None and ("linkedin", "https://linkedin.com/in/x", "github_social") in kinds(p.contacts)
    assert p.repositories == []


def test_incomplete_profiles_are_detected():
    from app.integrations.github.parsing import is_incomplete

    assert is_incomplete(user_node(2, topRepos={"nodes": [None, None]}))
    assert not is_incomplete(user_node(2))
    assert not is_incomplete(user_node(2, topRepos={"nodes": []}))  # no repositories at all is a real answer
