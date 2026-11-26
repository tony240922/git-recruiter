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
