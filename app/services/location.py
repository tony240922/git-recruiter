"""Free-text GitHub location normalization (pure, no I/O).

GitHub's `location` is free text ("SF Bay Area", "Bengaluru, India", "NYC").
We map it to (country_code, region) on a best-effort basis. Unknown stays None.
"""

from __future__ import annotations

import re

US_STATES: dict[str, str] = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa",
    "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire",
    "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee",
    "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming", "DC": "District of Columbia",
}  # fmt: skip

US_CITIES: dict[str, str] = {
    "san francisco": "California", "sf": "California", "bay area": "California",
    "silicon valley": "California", "los angeles": "California", "san diego": "California",
    "san jose": "California", "oakland": "California", "palo alto": "California",
    "mountain view": "California", "sunnyvale": "California", "berkeley": "California",
    "seattle": "Washington", "redmond": "Washington", "bellevue": "Washington",
    "portland": "Oregon", "new york": "New York", "nyc": "New York", "brooklyn": "New York",
    "boston": "Massachusetts", "cambridge, ma": "Massachusetts", "chicago": "Illinois",
    "austin": "Texas", "dallas": "Texas", "houston": "Texas", "san antonio": "Texas",
    "denver": "Colorado", "boulder": "Colorado", "atlanta": "Georgia", "miami": "Florida",
    "philadelphia": "Pennsylvania", "pittsburgh": "Pennsylvania", "phoenix": "Arizona",
    "salt lake city": "Utah", "minneapolis": "Minnesota", "detroit": "Michigan",
    "ann arbor": "Michigan", "raleigh": "North Carolina", "durham": "North Carolina",
    "nashville": "Tennessee", "washington dc": "District of Columbia",
    "washington, d.c.": "District of Columbia", "washington, dc": "District of Columbia",
    "columbus": "Ohio", "baltimore": "Maryland",
}  # fmt: skip

IN_REGIONS: dict[str, str] = {
    "bangalore": "Karnataka", "bengaluru": "Karnataka", "karnataka": "Karnataka",
    "mumbai": "Maharashtra", "pune": "Maharashtra", "maharashtra": "Maharashtra",
    "delhi": "Delhi", "new delhi": "Delhi", "gurgaon": "Haryana", "gurugram": "Haryana",
    "noida": "Uttar Pradesh", "hyderabad": "Telangana", "telangana": "Telangana",
    "chennai": "Tamil Nadu", "tamil nadu": "Tamil Nadu", "coimbatore": "Tamil Nadu",
    "kolkata": "West Bengal", "ahmedabad": "Gujarat", "gujarat": "Gujarat",
    "jaipur": "Rajasthan", "kochi": "Kerala", "kerala": "Kerala",
    "trivandrum": "Kerala", "thiruvananthapuram": "Kerala", "chandigarh": "Chandigarh",
    "indore": "Madhya Pradesh", "bhopal": "Madhya Pradesh", "lucknow": "Uttar Pradesh",
    "bhubaneswar": "Odisha", "visakhapatnam": "Andhra Pradesh",
}  # fmt: skip

US_COUNTRY_TERMS = ("united states", "usa", "u.s.a", "u.s.", "us", "united states of america")
IN_COUNTRY_TERMS = ("india", "bharat")

# Search terms used for GitHub `location:` qualifiers when only a country is chosen.
COUNTRY_SEARCH_TERMS: dict[str, list[str]] = {
    "US": [
        "United States", "USA", "California", "San Francisco", "New York", "Seattle", "Texas",
        "Austin", "Boston", "Chicago", "Washington", "Los Angeles", "Bay Area", "Colorado",
        "Massachusetts", "Illinois", "Georgia", "Florida", "Pennsylvania", "North Carolina",
        "Oregon", "Michigan", "Virginia", "New Jersey", "Minnesota", "Arizona", "Utah", "Ohio",
    ],
    "IN": [
        "India", "Bangalore", "Bengaluru", "Hyderabad", "Pune", "Mumbai", "Delhi", "Chennai",
        "Noida", "Gurgaon", "Gurugram", "Kolkata", "Ahmedabad", "Kerala", "Jaipur",
    ],
}  # fmt: skip

COUNTRY_NAMES = {"US": "United States", "IN": "India"}

# Locations naming one of these are a *known* other place (a fail), not missing information.
# Checked only after US / India detection, so "New Mexico", "Paris, TX" or "Athens, GA" still count as US.
# Left out on purpose because they are also common US places: Georgia, Jersey, Cambridge, Oxford, Birmingham,
# Toledo, Alexandria, Waterloo, Hamilton, Victoria, Richmond, Kingston, Arlington, Odessa, Puerto Rico, Guam, Samoa.
OTHER_COUNTRIES = (
    # Europe
    "united kingdom", "great britain", "britain", "uk", "u.k.", "england", "scotland", "wales", "northern ireland",
    "ireland", "germany", "deutschland", "france", "spain", "españa", "espana", "portugal", "italy", "italia",
    "netherlands", "nederland", "holland", "belgium", "belgië", "belgique", "luxembourg", "switzerland", "schweiz",
    "suisse", "austria", "österreich", "liechtenstein", "monaco", "andorra", "san marino", "malta", "sweden",
    "sverige", "norway", "norge", "denmark", "danmark", "finland", "suomi", "iceland", "estonia", "latvia",
    "lithuania", "poland", "polska", "czech", "czechia", "česko", "slovakia", "slovenia", "hungary", "magyarország",
    "romania", "bulgaria", "moldova", "ukraine", "україна", "belarus", "russia", "россия", "serbia", "srbija",
    "croatia", "hrvatska", "bosnia", "herzegovina", "montenegro", "albania", "kosovo", "macedonia", "greece",
    "ελλάδα", "cyprus", "turkey", "türkiye", "turkiye",
    # Americas
    "canada", "mexico", "méxico", "guatemala", "belize", "honduras", "el salvador", "nicaragua", "costa rica",
    "panama", "cuba", "haiti", "dominican republic", "dominica", "jamaica", "bahamas", "barbados", "trinidad",
    "grenada", "colombia", "venezuela", "ecuador", "peru", "bolivia", "brazil", "brasil", "paraguay", "uruguay",
    "argentina", "chile", "guyana", "suriname",
    # Asia / Middle East
    "china", "中国", "中國", "japan", "日本", "south korea", "north korea", "korea", "한국", "대한민국", "taiwan",
    "台湾", "台灣", "hong kong", "香港", "macau", "macao", "mongolia", "vietnam", "viet nam", "việt nam", "thailand",
    "cambodia", "laos", "myanmar", "burma", "malaysia", "singapore", "indonesia", "philippines", "brunei", "timor",
    "pakistan", "bangladesh", "sri lanka", "nepal", "bhutan", "maldives", "afghanistan", "iran", "iraq", "syria",
    "lebanon", "jordan", "israel", "palestine", "saudi arabia", "yemen", "oman", "uae", "united arab emirates",
    "qatar", "bahrain", "kuwait", "armenia", "azerbaijan", "kazakhstan", "uzbekistan", "kyrgyzstan", "tajikistan",
    "turkmenistan",
    # Africa
    "egypt", "libya", "tunisia", "algeria", "morocco", "sudan", "south sudan", "ethiopia", "eritrea", "djibouti",
    "somalia", "kenya", "uganda", "tanzania", "rwanda", "burundi", "congo", "cameroon", "nigeria", "niger", "chad",
    "ghana", "togo", "benin", "ivory coast", "côte d'ivoire", "cote d'ivoire", "senegal", "gambia", "guinea",
    "sierra leone", "liberia", "mali", "burkina faso", "mauritania", "cape verde", "cabo verde", "gabon",
    "angola", "zambia", "zimbabwe", "malawi", "mozambique", "madagascar", "mauritius", "seychelles", "namibia",
    "botswana", "south africa", "lesotho", "eswatini", "swaziland", "comoros",
    # Oceania
    "australia", "new zealand", "fiji", "papua", "tonga", "vanuatu",
)  # fmt: skip

CANADA_REGIONS = (
    "ontario", "quebec", "québec", "british columbia", "alberta", "nova scotia", "manitoba", "saskatchewan",
    "newfoundland", "prince edward island", "yukon", "nunavut", "northwest territories",
)  # fmt: skip
CANADA_REGION_CODES = frozenset({"ON", "QC", "BC", "AB", "MB", "SK", "NS", "NB", "NL", "PE", "YT", "NT", "NU"})

OTHER_CITIES = (
    # Canada
    "toronto", "vancouver", "montreal", "montréal", "ottawa", "calgary", "edmonton", "winnipeg", "halifax",
    "mississauga", "brampton", "markham", "kitchener", "guelph", "barrie", "burnaby", "gatineau", "saskatoon",
    # Europe
    "london", "manchester", "edinburgh", "glasgow", "dublin", "paris", "lyon", "marseille", "toulouse", "berlin",
    "munich", "münchen", "hamburg", "frankfurt", "cologne", "köln", "stuttgart", "düsseldorf", "amsterdam",
    "rotterdam", "utrecht", "eindhoven", "brussels", "antwerp", "zurich", "zürich", "geneva", "genève", "vienna",
    "wien", "prague", "praha", "budapest", "warsaw", "krakow", "kraków", "wroclaw", "wrocław", "gdansk", "gdańsk",
    "bucharest", "sofia", "belgrade", "zagreb", "ljubljana", "madrid", "barcelona", "valencia", "seville",
    "lisbon", "lisboa", "porto", "milan", "milano", "rome", "roma", "turin", "torino", "naples", "florence",
    "athens", "copenhagen", "stockholm", "gothenburg", "oslo", "helsinki", "tallinn", "riga", "vilnius", "minsk",
    "kyiv", "kiev", "kharkiv", "lviv", "odesa", "moscow", "novosibirsk", "istanbul", "ankara", "reykjavik",
    # Americas
    "guadalajara", "monterrey", "mexico city", "bogota", "bogotá", "medellin", "medellín", "lima", "quito",
    "caracas", "santiago", "buenos aires", "montevideo", "sao paulo", "são paulo", "rio de janeiro",
    "belo horizonte", "porto alegre", "curitiba", "recife", "florianopolis", "florianópolis", "campinas", "havana",
    # Asia / Middle East
    "beijing", "北京", "shanghai", "上海", "shenzhen", "深圳", "hangzhou", "杭州", "guangzhou", "chengdu", "wuhan",
    "nanjing", "tokyo", "東京", "osaka", "kyoto", "seoul", "서울", "busan", "taipei", "kuala lumpur", "ho chi minh",
    "saigon", "hanoi", "bangkok", "manila", "cebu", "jakarta", "bandung", "surabaya", "yogyakarta", "karachi",
    "lahore", "islamabad", "dhaka", "kathmandu", "colombo", "tehran", "riyadh", "jeddah", "doha", "dubai",
    "abu dhabi", "amman", "beirut", "tel aviv", "jerusalem", "haifa", "baku", "tbilisi", "yerevan", "almaty",
    "tashkent",
    # Africa
    "cairo", "casablanca", "tunis", "algiers", "lagos", "abuja", "accra", "nairobi", "kampala", "kigali",
    "addis ababa", "dar es salaam", "johannesburg", "cape town", "durban", "pretoria",
    # Oceania
    "sydney", "melbourne", "brisbane", "perth", "adelaide", "canberra", "auckland", "wellington",
)  # fmt: skip

OTHER_PLACE_TERMS = OTHER_COUNTRIES + CANADA_REGIONS + OTHER_CITIES
_OTHER_PLACE_RE = re.compile(
    r"(?<![a-z0-9])(?:" + "|".join(re.escape(t) for t in sorted(set(OTHER_PLACE_TERMS), key=len, reverse=True))
    + r")(?![a-z0-9])"
)

PASS, FAIL, UNKNOWN = "pass", "fail", "unknown"

_ABBR_RE = re.compile(r"(?:^|[,\s])([A-Z]{2})(?:$|[,\s])")


def _has_word(haystack: str, term: str) -> bool:
    return re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", haystack) is not None


def normalize_location(raw: str | None) -> tuple[str | None, str | None]:
    """Return (country_code, region) or (None, None) when unknown."""
    if not raw:
        return None, None
    text = raw.strip()
    low = f" {text.lower()} "

    for term, region in IN_REGIONS.items():
        if _has_word(low, term):
            return "IN", region
    if any(_has_word(low, t) for t in IN_COUNTRY_TERMS):
        return "IN", None

    for term, region in US_CITIES.items():
        if _has_word(low, term):
            return "US", region
    for name in US_STATES.values():
        if _has_word(low, name.lower()):
            return "US", name
    for m in _ABBR_RE.finditer(text):
        abbr = m.group(1)
        if abbr in US_STATES:
            return "US", US_STATES[abbr]
    if any(_has_word(low, t) for t in US_COUNTRY_TERMS):
        return "US", None
    return None, None


def mentions_other_place(raw: str | None) -> bool:
    """Does the location name a place outside the US and India (country, Canadian province, major city)?"""
    if not raw:
        return False
    if _OTHER_PLACE_RE.search(raw.lower()):
        return True
    # Canadian province codes, upper case like US state codes: "Barrie, ON", "Burnaby BC"
    return any(m.group(1) in CANADA_REGION_CODES for m in _ABBR_RE.finditer(raw))


def _region_matches(raw: str, region: str | None, region_query: str) -> bool:
    q = region_query.strip().lower()
    hay = f"{raw.lower()} {(region or '').lower()}"
    if q in hay:
        return True
    full = US_STATES.get(region_query.strip().upper(), "").lower()  # state abbreviation queries like "CA"
    return bool(full) and full in hay


def location_verdict(raw: str | None, country: str | None, region_query: str | None) -> str:
    """Does a free-text location satisfy the country / state-or-city filter? PASS, FAIL or UNKNOWN.

    UNKNOWN means the profile gives no usable location (empty, "Remote", "Earth", an unlisted place):
    we cannot tell, so we do not assume either way.
    """
    region_given = bool(region_query and region_query.strip())
    if not country and not region_given:
        return PASS
    if not raw or not raw.strip():
        return UNKNOWN
    code, region = normalize_location(raw)
    region_ok = _region_matches(raw, region, region_query) if region_given else True
    if country and code != country:
        if code is None and not mentions_other_place(raw):
            return PASS if region_given and region_ok else UNKNOWN
        return FAIL
    if not region_ok:
        return FAIL if code is not None or mentions_other_place(raw) else UNKNOWN
    return PASS


def search_terms_for(country: str | None, region_query: str | None) -> list[str]:
    if region_query and region_query.strip():
        q = region_query.strip()
        full = US_STATES.get(q.upper()) if country == "US" else None
        return [full or q]
    if country in COUNTRY_SEARCH_TERMS:
        return list(COUNTRY_SEARCH_TERMS[country])
    return [""]  # no location qualifier
