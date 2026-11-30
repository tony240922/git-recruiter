"""GraphQL documents. One batched `nodes(ids:)` call fetches up to ~20 full profiles."""

PROFILE_FIELDS = """
  ... on User {
    databaseId
    id
    login
    name
    email
    bio
    company
    location
    websiteUrl
    twitterUsername
    isHireable
    avatarUrl
    url
    createdAt
    updatedAt
    followers { totalCount }
    repositories(privacy: PUBLIC) { totalCount }
    socialAccounts(first: 10) { nodes { provider url displayName } }
    contributionsCollection(from: $since) {
      totalCommitContributions
      totalPullRequestContributions
      totalIssueContributions
      totalPullRequestReviewContributions
      totalRepositoryContributions
    }
    topRepos: repositories(
      first: 10
      ownerAffiliations: OWNER
      isFork: false
      privacy: PUBLIC
      orderBy: { field: PUSHED_AT, direction: DESC }
    ) {
      nodes {
        name
        url
        description
        homepageUrl
        stargazerCount
        pushedAt
        primaryLanguage { name }
        languages(first: 5, orderBy: { field: SIZE, direction: DESC }) { nodes { name } }
        repositoryTopics(first: 8) { nodes { topic { name } } }
      }
    }
    # the projects the developer chose to showcase on their profile (their GitHub portfolio)
    pinnedItems(first: 6, types: [REPOSITORY]) {
      nodes {
        ... on Repository {
          name
          url
          description
          homepageUrl
          stargazerCount
          primaryLanguage { name }
        }
      }
    }
  }
"""

PROFILES_QUERY = (
    """
query Profiles($ids: [ID!]!, $since: DateTime!) {
  rateLimit { cost remaining limit resetAt }
  nodes(ids: $ids) {
"""
    + PROFILE_FIELDS
    + """
  }
}
"""
)

VIEWER_QUERY = """
query { viewer { login } rateLimit { remaining limit resetAt } }
"""


def profile_readme_query(count: int) -> str:
    """One GraphQL request for the profile READMEs (repository <login>/<login>) of `count` users.
    Logins are passed as variables $l0..$lN, never pasted into the query."""
    blob = "... on Blob { text }"
    parts = [
        f'u{i}: repository(owner: $l{i}, name: $l{i}) {{ a: object(expression: "HEAD:README.md") {{ {blob} }} '
        f'b: object(expression: "HEAD:readme.md") {{ {blob} }} }}'
        for i in range(count)
    ]
    params = ", ".join(f"$l{i}: String!" for i in range(count))
    body = "\n  ".join(["rateLimit { cost remaining limit resetAt }", *parts])
    return f"query Readmes({params}) {{\n  {body}\n}}"
