"""Read employers' own public job boards. Hosts and board names are fixed here, never user input."""
from __future__ import annotations

import datetime as dt
import hashlib
import html
import json
import re

import httpx
from bs4 import BeautifulSoup

MAX_BYTES = 16_000_000
MAX_DESCRIPTION = 20_000
URLS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{}/jobs?content=true",
    "lever": "https://api.lever.co/v0/postings/{}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{}",
}
# Each board returned at least one India-located role when checked on 30 December 2026.
_BOARDS = {
    "greenhouse": (
        "groww razorpaysoftwareprivatelimited:Razorpay inmobi:InMobi glance highradius:HighRadius sigmoid zenoti hackerrank:HackerRank "
        "truecaller druva observeai:Observe.AI fourkites:FourKites project44:project44 turing okta mongodb:MongoDB zscaler "
        "purestorage:Pure_Storage databricks point72:Point72 stripe rubrik smartsheet alphasense:AlphaSense celonis gitlab:GitLab roblox "
        "fivetran netskope imc:IMC_Trading deliveroo jfrog:JFrog gleanwork:Glean appian towerresearchcapital:Tower_Research_Capital "
        "gomotive:Motive twilio sumologic:Sumo_Logic sentinellabs:SentinelOne elastic toast zuora anthropic zoominfo:ZoomInfo commvault "
        "harnessinc:Harness samsara datadog worldquant:WorldQuant flexport coinbase newrelic:New_Relic singlestore:SingleStore yugabyte:YugabyteDB "
        "tenstorrent 6sense:6sense launchdarkly:LaunchDarkly bitgo:BitGo agoda mixpanel neo4j:Neo4j waymo airbnb figma c3iot:C3_AI adyen qualtrics bloomreach "
        "nice:NICE noventiq a3c41b8b71eff8c4:Ivanti zocdoc aviatrix chainguard energyexemplarllc:Energy_Exemplar epickids:Epic_Kids "
        "greenlandinvestmentmanagement:Greenland_Investment_Management karya roboyo sambanovasystems:SambaNova scopely "
        "sonicwall:SonicWall sureify capco connectwise:ConnectWise cordance emergenceai:Emergence_AI newsweek "
        "vmlenterprisesolutions:VML_Enterprise_Solutions alphasenseindia:AlphaSense anaplan conviva dunnhumby:dunnhumby gallup "
        "kraftonindia:KRAFTON_India legion modulrfinance:Modulr momentumfinancialservicesgroup:Momentum_Financial_Services_Group "
        "nasdaq skildai-careers:Skild_AI startree:StarTree tide truveta veeamsoftware:Veeam_Software wpp:WPP "
    ),
    "lever": (
        "paytm meesho hevodata:Hevo_Data zeta levelai:Level_AI mindtickle entrata nium jumpcloud:JumpCloud 100ms:100ms fampay:FamPay cred:CRED "
        "egen netomi appzen:AppZen shyftlabs:ShyftLabs crypto:Crypto.com sonatype enveda veeva "
        "brillio-2:Brillio aeratechnology:Aera_Technology Sprinto onit trackmind Wayground cin7 distro dnb:Dun_&_Bradstreet "
        "uei:Universal_Electronics uvcyber:UltraViolet_Cyber weloglobal:Welo_Global firemon:FireMon matillion vendavo "
    ),
    "ashby": (
        "sarvam atlys airwallex openai:OpenAI kong snowflake signoz:SigNoz clickhouse:ClickHouse elevenlabs:ElevenLabs spotdraft:SpotDraft "
        "atlan harvey notion redis gigaml:GigaML "
        "rezolv:Rezolv_AI bolna:Bolna_AI lyzr uptimeai:UptimeAI Certa glomo:Glomopay humanarchive:Human_Archive kantiv netgear:NETGEAR "
        "prelude sieve sophos actcareers:Act span:SPAN bureau neuralconcept:Neural_Concept refoldai:Refold_AI Arcfront "
        "aiprise:AiPrise arrive buspatrol:BusPatrol cartesia cerebras:Cerebras_Systems certifyos:CertifyOS cynlr:CynLr darkroom "
        "gen-digital:Gen_Digital granica grvt:GRVT liveramp-inc:LiveRamp metaforms oaknorth:OakNorth opengov:OpenGov "
        "outmarket:Outmarket_AI pramaana-labs:Pramaana_Labs reactivemarkets:Reactive_Markets "
    ),
}


def _registry():
    result = {}
    for provider, boards in _BOARDS.items():
        for entry in boards.split():
            slug, _, name = entry.partition(":")
            result[f"{provider}:{slug}"] = name.replace("_", " ") or slug.title()
    return result


BOARDS = _registry()

CITIES = {
    "Bengaluru": r"bengaluru|bangalore", "Hyderabad": r"hyderabad", "Pune": r"pune", "Delhi NCR": r"delhi|gurgaon|gurugram|noida|ncr",
    "Mumbai": r"mumbai|navi mumbai", "Chennai": r"chennai", "Kolkata": r"kolkata", "Ahmedabad": r"ahmedabad|gandhinagar",
}
_CITIES = {name: re.compile(rf"\b(?:{pattern})\b", re.I) for name, pattern in CITIES.items()}
_INDIA = re.compile(r"\bindia\b", re.I)
_REMOTE = re.compile(r"\bremote\b|\bwork from home\b", re.I)
_OPEN_REMOTE_NOISE = re.compile(r"\b(?:remote|work from home|global|globally|worldwide|anywhere|apac|asia|fully|first|friendly|in|the|world)\b|[^a-z]+", re.I)
_TECH = re.compile(
    r"\b(?:engineer|engineering|developer|programmer|sde|sdet|swe|sre|devops|software|full[- ]?stack|front[- ]?end|back[- ]?end|"
    r"data (?:scientist|analyst|science|engineer)|machine learning|ml|ai researcher|research scientist|security analyst|architect|member of technical staff|mts)\b", re.I)
_NOT_TECH = re.compile(r"\b(?:sales|recruiter|recruiting|talent|marketing|account (?:executive|manager)|business development|civil|mechanical|facilities|enablement|representative|"
    r"electrical|structural|hvac|materials|publishing|publication|supplier|field service|trade operations)\b", re.I)
# Chip and circuit design, unless the title also says it is software.
_HARDWARE = re.compile(r"\b(?:analog|mixed-signal|rtl|asic|fpga|physical design|design verification|ic design|hardware)\b", re.I)
_SOFTWARE = re.compile(r"\b(?:software|firmware|embedded|developer)\b", re.I)
_SENIOR = re.compile(r"\b(?:senior|sr|staff|principal|lead|leader|manager|director|head|vp|vice president|architect|distinguished|fellow|iii|iv|v|l[5-9])\b|\b(?:engineer|developer|sde|scientist|analyst|level)[ ,-]*[3-6]\b", re.I)
_MID = re.compile(r"\b(?:ii|intermediate|sde[- ]?2|l4|mid[- ]level)\b|\b(?:engineer|developer|scientist|analyst|level)[ ,-]*2\b", re.I)
_ELSEWHERE = re.compile(r"\b(?:federal|onsite|emea|latam|usa?|uk|canada|europe|brazil|mexico)\b", re.I)
_INTERN = re.compile(r"\b(?:intern|internship|trainee|apprentice|co-op)\b", re.I)
_ENTRY = re.compile(r"\b(?:graduate|new grad|fresher|entry[- ]level|junior|jr|associate|sde[- ]?1|campus|early career)\b", re.I)
_YEARS = re.compile(r"\b(\d{1,2})\s*\+?\s*(?:(?:-|–|—|to)\s*\d{1,2}\s*\+?\s*)?(?:years?|yrs?)\b", re.I)

# Explicit patterns avoid treating ordinary words ("go to market", "product") as skills.
_SKILLS = {
    "Python": r"python", "Java": r"java", "JavaScript": r"javascript|js", "TypeScript": r"typescript", "React": r"react(?:\.?js)?", "Angular": r"angular(?:js)?",
    "Vue": r"vue(?:\.?js)?", "Next.js": r"next\.?js", "Node.js": r"node(?:\.?js)", "Kotlin": r"kotlin", "Swift": r"swift", "Android": r"android", "iOS": r"ios",
    "Flutter": r"flutter", "React Native": r"react native", "C++": r"c\+\+", "C#": r"c#", ".NET": r"(?:asp)?\.net|dotnet", "Rust": r"rust", "Ruby": r"ruby", "PHP": r"php", "Scala": r"scala",
    "SQL": r"sql", "PostgreSQL": r"postgres(?:ql)?", "MySQL": r"mysql", "MongoDB": r"mongodb", "Redis": r"redis", "Elasticsearch": r"elasticsearch", "Cassandra": r"cassandra",
    "Kafka": r"kafka", "Spark": r"(?:apache |py)?spark", "Airflow": r"airflow", "Snowflake": r"snowflake", "dbt": r"dbt", "AWS": r"aws|amazon web services", "Azure": r"azure",
    "GCP": r"gcp|google cloud", "Docker": r"docker", "Kubernetes": r"kubernetes|k8s", "Terraform": r"terraform", "Jenkins": r"jenkins", "CI/CD": r"ci/cd", "Linux": r"linux",
    "Git": r"git", "GraphQL": r"graphql", "REST APIs": r"rest(?:ful)? apis?", "gRPC": r"grpc", "Microservices": r"micro-?services", "FastAPI": r"fastapi", "Django": r"django",
    "Flask": r"flask", "Spring": r"spring(?: ?boot)?", "Machine learning": r"machine learning", "PyTorch": r"pytorch", "TensorFlow": r"tensorflow", "LLMs": r"llms?|large language models?|generative ai|gen ?ai",
    "RAG": r"rag|retrieval[- ]augmented", "Tableau": r"tableau", "Power BI": r"power ?bi", "Selenium": r"selenium", "Playwright": r"playwright", "Prometheus": r"prometheus", "Grafana": r"grafana",
    "HTML/CSS": r"html5?|css3?|sass|scss", "Redux": r"redux", "Tailwind CSS": r"tailwind(?: ?css)?", "Express": r"express\.?js", "NestJS": r"nest\.?js", "Laravel": r"laravel",
    "Ruby on Rails": r"ruby on rails|ror|rails (?:developer|engineer|framework)", "Hibernate": r"hibernate", "Objective-C": r"objective[- ]c", "SwiftUI": r"swiftui", "Jetpack Compose": r"jetpack compose",
    "Oracle": r"oracle|pl/sql", "SQL Server": r"(?:ms|microsoft) ?sql(?: server)?|sql server|t-sql", "DynamoDB": r"dynamo ?db", "Firebase": r"firebase|firestore", "RabbitMQ": r"rabbit ?mq",
    "Databricks": r"databricks", "BigQuery": r"big ?query", "Redshift": r"redshift", "Hadoop": r"hadoop", "Flink": r"flink", "ETL": r"etl|elt", "Looker": r"looker",
    "Pandas": r"pandas", "NumPy": r"numpy", "scikit-learn": r"scikit[- ]learn|sklearn", "Deep learning": r"deep learning|neural networks?", "NLP": r"nlp|natural language processing",
    "Computer vision": r"computer vision|opencv", "MLOps": r"ml ?ops", "MLflow": r"ml ?flow", "Hugging Face": r"hugging ?face", "LangChain": r"lang ?chain", "LangGraph": r"lang ?graph",
    "LlamaIndex": r"llama ?index", "MCP": r"mcp|model context protocol", "Prompt engineering": r"prompt engineering",
    "Vector databases": r"vector (?:databases?|dbs?|stores?)|pinecone|weaviate|milvus|faiss|qdrant|chroma ?db|pgvector",
    "GitHub Actions": r"github actions", "GitLab CI": r"gitlab[- ]ci(?:/cd)?", "CircleCI": r"circle ?ci", "Argo CD": r"argo ?cd", "Ansible": r"ansible", "Helm": r"helm", "CloudFormation": r"cloudformation",
    "Shell scripting": r"bash|shell[- ]script(?:s|ing)?|unix shell", "PowerShell": r"powershell", "TCP/IP": r"tcp[/ -]?ip", "Datadog": r"datadog", "Splunk": r"splunk", "New Relic": r"new relic",
    "ELK stack": r"elk|kibana|logstash", "OpenTelemetry": r"open ?telemetry", "SIEM": r"siem", "OWASP": r"owasp", "Penetration testing": r"penetration test(?:s|ing)?|pen[- ]?test(?:s|ing)?", "OAuth": r"oauth(?: ?2(?:\.0)?)?",
    "Cypress": r"cypress", "Postman": r"postman", "REST Assured": r"rest[- ]?assured", "Appium": r"appium", "JMeter": r"jmeter", "JUnit": r"junit", "TestNG": r"testng", "Cucumber": r"cucumber",
    "Test automation": r"test automation|automation test(?:s|ing)?", "Manual testing": r"manual test(?:s|ing)?", "Data structures": r"data structures?|dsa", "OOP": r"oops?|object[- ]oriented(?: programming| design)?",
    "Salesforce": r"salesforce (?:develop\w+|engineer\w*|admin\w*|platform|certified)|lightning web components?|visualforce|soql", "ServiceNow": r"servicenow",
}
# These run on lowercased text. The bare pattern runs first because it is several times faster and rules out most skills.
_QUICK = {name: re.compile(pattern) for name, pattern in _SKILLS.items()}
_SKILL_PATTERNS = {name: re.compile(rf"(?<![\w.+#-])(?:{pattern})(?![\w+#])") for name, pattern in _SKILLS.items()}
_SKILL_PATTERNS["Go"] = re.compile(r"\bGolang\b|\bgolang\b|(?<![\w-])Go(?=\s*(?:[,/;)]|\bor\b|\band\b(?! )|$))", re.M)
# One-letter and everyday names count only in capitals, and only where a list of skills would put them.
_LISTED = r"(?=\s*(?:[,/;)|]|\bor\b|\band\b|$))"
_SKILL_PATTERNS["C"] = re.compile(r"(?<![\w.&'’+#-])C(?=\s*(?:/|,|&|\band\b|\bor\b)\s*C\+\+)|(?<=[,/|] )C(?=\s*[,/|])|\b[Ee]mbedded C\b(?![+#])|\bC (?:programming|language)\b")
_SKILL_PATTERNS["R"] = re.compile(r"(?:[,/|(]\s*|\bor |\band )R" + _LISTED + r"|\bR (?:programming|language)\b|\bRStudio\b", re.M)
_SKILL_PATTERNS["Excel"] = re.compile(r"\b(?:MS|Microsoft|Advanced|advanced)[ -]Excel\b|(?<![\w-])Excel" + _LISTED, re.M)
_TYPED = {"go": "Go", "c": "C", "r": "R", "excel": "Excel"}
# Part of each posting's hash, so a change to the skills re-reads postings that have not changed.
_SKILLS_VERSION = hashlib.sha256(repr([(name, pattern.pattern) for name, pattern in _SKILL_PATTERNS.items()]).encode()).hexdigest()


class BoardError(RuntimeError):
    pass


def find_skills(text: str) -> list[str]:
    lowered = text.lower()
    return [name for name, pattern in _SKILL_PATTERNS.items()
            if (_QUICK[name].search(lowered) and pattern.search(lowered) if name in _QUICK else pattern.search(text))]


def canonical_skill(value: str) -> str:
    found = find_skills(value.strip())
    if value.strip().lower() in _TYPED:
        return _TYPED[value.strip().lower()]
    return found[-1] if found and len(value.split()) <= 3 else value.strip()


def is_tech(title: str) -> bool:
    if not _TECH.search(title) or _NOT_TECH.search(title):
        return False
    return not _HARDWARE.search(title) or bool(_SOFTWARE.search(title))


def place(location: str, country: str = "") -> dict:
    cities = [name for name, pattern in _CITIES.items() if pattern.search(location)]
    in_india = bool(cities or _INDIA.search(location) or country.strip().lower() in {"in", "india"})
    remote = bool(_REMOTE.search(location))
    open_remote = remote and not _OPEN_REMOTE_NOISE.sub("", location)
    return {"cities": cities, "in_india": in_india, "remote": remote and (in_india or open_remote)}


def required_years(text: str) -> int | None:
    values = []
    for match in _YEARS.finditer(text):
        nearby = text[max(0, match.start() - 60):match.end() + 80].lower()
        if "experience" in nearby and int(match.group(1)) <= 20:
            values.append(int(match.group(1)))
    return max(values) if values else None


def level_for(title: str, years: int | None) -> str:
    if _INTERN.search(title):
        return "intern"
    if _SENIOR.search(title) or (years is not None and years >= 5):
        return "senior"
    if _MID.search(title) or (years is not None and years >= 3):
        return "mid"
    if _ENTRY.search(title) or years is not None:
        return "entry"
    return "unknown"


def plain(value: str) -> str:
    text = BeautifulSoup(value, "html.parser").get_text("\n")
    return re.sub(r"\n\s*\n+", "\n", re.sub(r"[ \t\xa0]+", " ", text)).strip()


def _date(value) -> dt.datetime | None:
    try:
        if isinstance(value, (int, float)):
            return dt.datetime.fromtimestamp(value / 1000, dt.timezone.utc)
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        return (parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.timezone.utc)).astimezone(dt.timezone.utc)
    except (AttributeError, ValueError, OverflowError, OSError):
        return None


def _raw(provider: str, item: dict) -> dict | None:
    """Normalize provider fields. The date is only ever the provider's publication date."""
    if provider == "greenhouse":
        return {"id": item["id"], "title": item["title"], "location": (item.get("location") or {}).get("name") or "", "country": "",
                "url": item["absolute_url"], "posted_at": _date(item.get("first_published")), "body": html.unescape(item.get("content") or "")}
    if provider == "lever":
        categories = item.get("categories") or {}
        places = categories.get("allLocations") or [categories.get("location") or ""]
        lists = "".join(f"<h3>{part.get('text', '')}</h3>{part.get('content', '')}" for part in item.get("lists") or [])
        location = ", ".join(filter(None, places))
        if item.get("workplaceType") == "remote" and not _REMOTE.search(location):
            location += " (Remote)"
        return {"id": item["id"], "title": item["text"], "location": location, "country": item.get("country") or "", "url": item["hostedUrl"],
                "posted_at": _date(item.get("createdAt")), "body": (item.get("description") or "") + lists + (item.get("additional") or "")}
    if item.get("isListed") is False:
        return None
    location = "; ".join(filter(None, [item.get("location")] + [part.get("location") for part in item.get("secondaryLocations") or []]))
    if item.get("isRemote") and not _REMOTE.search(location):
        location += " (Remote)"
    country = ((item.get("address") or {}).get("postalAddress") or {}).get("addressCountry") or ""
    return {"id": item["id"], "title": item["title"], "location": location, "country": country, "url": item["jobUrl"],
            "posted_at": _date(item.get("publishedAt")), "body": item.get("descriptionHtml") or ""}


def parse_board(provider: str, payload) -> list[dict]:
    items = payload if provider == "lever" else payload.get("jobs") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise BoardError("The board returned an unexpected format.")
    result = []
    for item in items:
        try:
            raw = _raw(provider, item)
        except (KeyError, TypeError, AttributeError):
            continue
        if raw is None or not raw["url"].startswith("https://") or not is_tech(raw["title"]):
            continue
        where = place(raw["location"], raw.pop("country"))
        if not where["in_india"] and _ELSEWHERE.search(raw["title"]):
            continue
        if not (where["in_india"] or where["remote"]):
            continue
        raw["title"], raw["location"] = " ".join(raw["title"].split())[:240], raw["location"][:240]
        raw["external_id"] = str(raw.pop("id"))[:120]
        raw["content_hash"] = hashlib.sha256("\0".join((raw["title"], raw["location"], raw["url"], raw["body"], _SKILLS_VERSION)).encode()).hexdigest()
        result.append({**raw, **where})
    return result


def details(posting: dict) -> dict:
    """HTML parsing is the costly part, so callers run this only for new or changed postings."""
    text = plain(posting["body"])[:MAX_DESCRIPTION]
    years = required_years(text)
    return {"description": text, "skills": find_skills(posting["title"] + "\n" + text), "min_years": years, "level": level_for(posting["title"], years)}


def fetch_board(key: str, client: httpx.Client) -> list[dict]:
    provider, slug = key.split(":", 1)
    chunks, size = [], 0
    try:
        with client.stream("GET", URLS[provider].format(slug)) as response:
            if response.status_code != 200:
                raise BoardError(f"The board returned HTTP {response.status_code}.")
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > MAX_BYTES:
                    raise BoardError("The board response was too large.")
                chunks.append(chunk)
        return parse_board(provider, json.loads(b"".join(chunks)))
    except httpx.HTTPError as exc:
        raise BoardError(f"The board could not be reached ({type(exc).__name__}).") from exc
    except ValueError as exc:
        raise BoardError("The board returned unreadable data.") from exc
