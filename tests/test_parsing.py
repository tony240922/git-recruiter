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


README = """# Hi, I'm Jane
[![Resume](https://img.shields.io/badge/Resume-PDF-red)](https://jane.dev/Jane_Doe_Resume.pdf)
[![LinkedIn](https://img.shields.io/badge/-LinkedIn-blue)](https://linkedin.com/in/jane)
- [Resume Parser](https://github.com/jane/resume-parser), a tool I built
- [opencv experiments](https://github.com/jane/opencv-play)
![Resume](https://example.com/resume.png)
<a href="https://drive.google.com/file/d/abc/view"><img src="https://img.shields.io/badge/-Resume-green" alt=""></a>
"""


def test_resume_links_in_a_profile_readme():
    from app.integrations.github.parsing import resume_links_in_readme

    assert resume_links_in_readme(README, "jane", "Jane Doe") == [
        "https://jane.dev/Jane_Doe_Resume.pdf",  # a badge labelled Resume
        "https://drive.google.com/file/d/abc/view",  # an HTML link whose badge says Resume
    ]  # the resume *parser* project, the LinkedIn badge and a bare image are not resumes
    assert resume_links_in_readme("📄 [My CV](./docs/cv.pdf)", "bob") == ["https://github.com/bob/bob/blob/HEAD/docs/cv.pdf"]
    assert resume_links_in_readme("[Download résumé](https://x.io/r)", "bob") == ["https://x.io/r"]
    assert resume_links_in_readme("[Portfolio & résumé](https://bob.github.io/)", "bob") == ["https://bob.github.io/"]
    assert resume_links_in_readme("[Portfolio](https://bob.github.io/)", "bob") == []
    assert resume_links_in_readme("Find it at https://bob.dev/cv/ or https://bob.dev/blog", "bob") == ["https://bob.dev/cv/"]
    assert resume_links_in_readme("[resume]: https://bob.dev/r\nSee [my resume][resume]", "bob") == ["https://bob.dev/r"]
    assert resume_links_in_readme("[Resume](mailto:bob@x.io) [CV](#cv)", "bob") == []
    assert resume_links_in_readme(None, "bob") == [] and resume_links_in_readme("", "bob") == []


def test_resume_repositories_are_recognised_strictly():
    from app.integrations.github.parsing import resume_repos

    def repo(name, description=None, homepage=None, owner="tk"):
        return {"name": name, "url": f"https://github.com/{owner}/{name}", "description": description, "homepageUrl": homepage}

    node = user_node(9, login="tk", topRepos={"nodes": [
        repo("resume", homepage="https://tk.github.io/resume"), repo("tk-cv"), repo("cv-llm-goat"), repo("fruit_ninja_cv"),
        repo("resume-parser"), repo("notes", "My resume and cover letters, in LaTeX"), repo("tool", "My resume builder"),
    ]}, pinnedItems={"nodes": [repo("cv", owner="someone-else")]})
    assert resume_repos(node) == [
        ("https://tk.github.io/resume", "resume"),  # its website is the rendered resume
        ("https://github.com/tk/tk-cv", "tk-cv"),
        ("https://github.com/tk/notes", "notes"),
    ]  # someone else's pinned "cv", computer-vision projects and resume tools are not their resume


def test_resume_contacts_and_readme_state():
    p = parse_profile(user_node(2, _readmeResumes=["https://dev2.example.com/cv.pdf"]))
    assert ("resume_link", "https://dev2.example.com/cv.pdf", "github_readme") in kinds(p.contacts) and p.readme_checked
    assert not parse_profile(user_node(2)).readme_checked
    assert parse_profile(user_node(2, _readmeResumes=[])).readme_checked  # looked, nothing found
