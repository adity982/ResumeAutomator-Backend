"""Rank kinds of role against a list of skills, using what open postings actually ask for."""
from __future__ import annotations

import re
from collections import Counter
from functools import lru_cache

from . import feed, openings

MIN_POSTINGS = 5  # Fewer postings say more about one employer than about the role.
COMMON = 0.1  # Ignore skills that fewer than one in ten postings mention.
ESSENTIAL = 0.75  # Asked for by this share of postings: without it, most applications fail.
FRESH_DAYS = 60  # Matches the age at which the feed says to skip a posting.
SHOWN_OPENINGS = 3

# Postings list these as alternatives ("Java, Python or Go"), so any one of them meets the requirement.
_ALTERNATIVES = {
    "a programming language": ("Python", "Java", "Go", "C++", "C#", "Ruby", "PHP", "Scala", "Rust", "Kotlin", "Swift", "JavaScript", "TypeScript", "Node.js", ".NET", "C", "R", "Objective-C"),
    "a cloud platform": ("AWS", "Azure", "GCP"),
    "a frontend framework": ("React", "Angular", "Vue", "Next.js"),
    "a backend framework": ("Spring", "Django", "Flask", "FastAPI", "Express", "NestJS", "Laravel", "Ruby on Rails"),
    "a SQL database": ("SQL", "PostgreSQL", "MySQL", "Oracle", "SQL Server"),
    "a NoSQL store": ("MongoDB", "Redis", "Cassandra", "Elasticsearch", "DynamoDB", "Firebase"),
    "a dashboard tool": ("Tableau", "Power BI", "Looker"),
    "a machine learning framework": ("PyTorch", "TensorFlow", "scikit-learn"),
    "a monitoring tool": ("Prometheus", "Grafana", "Datadog", "Splunk", "New Relic", "ELK stack", "OpenTelemetry"),
    "a browser testing tool": ("Selenium", "Playwright", "Cypress"),
    "containers": ("Docker", "Kubernetes"),
    "build pipelines": ("CI/CD", "Jenkins", "GitHub Actions", "GitLab CI", "CircleCI", "Argo CD"),
    "a mobile platform": ("Android", "iOS", "Flutter", "React Native"),
    "a mobile interface toolkit": ("SwiftUI", "Jetpack Compose"),
    "infrastructure as code": ("Terraform", "CloudFormation", "Ansible"),
    "a data warehouse": ("Snowflake", "Databricks", "BigQuery", "Redshift"),
    "a big data engine": ("Spark", "Hadoop", "Flink"),
    "a message queue": ("Kafka", "RabbitMQ"),
    "a Python data library": ("Pandas", "NumPy"),
    "an LLM framework": ("LangChain", "LangGraph", "LlamaIndex"),
    "a scripting language": ("Shell scripting", "PowerShell"),
    "a unit testing tool": ("JUnit", "TestNG"),
    "an API testing tool": ("Postman", "REST Assured"),
    "computer science fundamentals": ("Data structures", "OOP"),
}
_GROUP_OF = {skill: group for group, skills in _ALTERNATIVES.items() for skill in skills}

# The first matching pattern wins, so specific roles come before general ones.
# The last item is the title filter to use in the daily feed.
_ROLES = (
    ("ml", "Machine learning and AI engineer", r"machine learning|\bml\b|\bmlops\b|\bai\b|\bllm\b|\bnlp\b|deep learning|computer vision|applied scientist|research scientist|research engineer", ["Machine learning", "ML", "AI", "Research engineer"]),
    ("data-science", "Data scientist", r"data scien", ["Data scien"]),
    ("data-analyst", "Data analyst", r"data analy|analytics engineer|business intelligence|\bbi\b", ["Data analy", "Analytics engineer", "Business intelligence"]),
    ("data-engineer", "Data engineer", r"data engineer|data ?ops|data platform|data warehouse|\betl\b|big data|database", ["Data engineer", "Data platform", "DataOps", "Database"]),
    ("security", "Security engineer", r"security|devsecops|\bsoc\b", ["Security", "DevSecOps"]),
    ("devops", "DevOps and site reliability engineer", r"dev ?ops|\bsre\b|reliab?i?l?i?ty|infrastructure|cloud engineer|platform engineer|systems? engineer|production engineer", ["DevOps", "Reliability", "SRE", "Infrastructure", "Cloud engineer", "Platform engineer"]),
    ("qa", "QA and test engineer", r"\bqa\b|\bsdet\b|quality|\btest(?:ing)?\b|automation engineer", ["QA", "SDET", "Quality", "Test"]),
    ("mobile", "Mobile developer", r"android|\bios\b|mobile|flutter|react native", ["Android", "iOS", "Mobile", "Flutter"]),
    ("full-stack", "Full stack developer", r"full[- ]?stack", ["Full stack", "Full-stack", "Fullstack"]),
    ("frontend", "Frontend developer", r"front[- ]?end|\bui\b|\bweb (?:developer|engineer)|\breact\b", ["Frontend", "Front end", "Front-end", "UI", "Web developer"]),
    ("backend", "Backend developer", r"back[- ]?end|\bapi\b|\bjava\b|\bpython\b|\bgolang\b|node\.?js", ["Backend", "Back end", "Back-end"]),
    ("support", "Support and solutions engineer", r"support|solutions?|customer|forward deployed|technical services", ["Support", "Solution", "Customer"]),
    ("software", "Software engineer (general)", r"software|\bsde\b|\bswe\b|developer|programmer|member of technical staff|\bmts\b|^(?:\w+ )?engineer(?: i{1,3})?$", ["Software", "SDE", "Developer"]),
)
_PATTERNS = tuple((key, re.compile(pattern, re.I)) for key, _, pattern, _ in _ROLES)
_LEVELS = {"entry": {"intern", "entry", "unknown"}, "mid": {"entry", "mid", "unknown"}, "any": None}


@lru_cache(maxsize=20_000)
def role_for(title: str) -> str | None:
    return next((key for key, pattern in _PATTERNS if pattern.search(title)), None)


def strength(match: int) -> str:
    return "strong" if match >= 60 else "partial" if match >= 40 else "low"


@lru_cache(maxsize=20_000)
def requirements(skills: tuple[str, ...]) -> dict[str, frozenset[str]]:
    """Group a posting's skills into separate requirements, each met by any skill in its set."""
    result: dict[str, set[str]] = {}
    for skill in skills:
        result.setdefault(_GROUP_OF.get(skill, skill), set()).add(skill)
    return {need: frozenset(options) for need, options in result.items()}


def coverage(skills: tuple[str, ...], have: set[str]) -> float:
    needs = requirements(skills).values()
    # Meeting the only requirement a posting mentions is weak evidence, so assume at least three.
    return sum(not options.isdisjoint(have) for options in needs) / max(len(needs), 3)


def ranked(counts: Counter) -> list[tuple[str, int]]:
    """Most common first, and by name when equal, so the same resume always gets the same wording."""
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))


def rank_roles(db, skills: list[str], experience: str) -> dict:
    """Match is the geometric mean of two shares, so a role must both want these skills and use them.

    needs_met: the average share of each open posting's requirements that the skills meet.
    skills_used: how often postings for this role ask for each skill, next to the role that asks for it most.
    Without the second, broad roles that want a little SQL and Python would suit every developer.
    """
    moment, have, levels = feed.now_utc(), set(skills), _LEVELS[experience]
    groups: dict[str, list] = {}
    for posting in openings.current(db, moment - feed.TRUST_FOR):
        role = role_for(posting.title)
        if role:
            groups.setdefault(role, []).append(posting)
    described_by = {key: [posting for posting in postings if posting.skills] for key, postings in groups.items()}
    described_by = {key: postings for key, postings in described_by.items() if len(postings) >= MIN_POSTINGS}
    # Many postings list the same skills, so each distinct list is scored once and weighted by how often it occurs.
    lists_by = {key: Counter(posting.skills for posting in postings) for key, postings in described_by.items()}
    asks = {}
    for key, lists in lists_by.items():
        asks[key] = Counter()
        for wanted, count in lists.items():
            for skill in wanted:
                asks[key][skill] += count
    met_share = {wanted: coverage(wanted, have) for wanted in {posting.skills for postings in groups.values() for posting in postings}}
    # Adding MIN_POSTINGS stops a role with few postings from looking like the main user of a skill.
    rate = {skill: {key: asks[key][skill] / (len(postings) + MIN_POSTINGS) for key, postings in described_by.items()} for skill in have}
    known = [by_role for by_role in rate.values() if any(by_role.values())]
    result = []
    for key, name, _, titles in _ROLES:
        described = described_by.get(key)
        if not described:
            continue
        needs_met = sum(met_share[wanted] * count for wanted, count in lists_by[key].items()) / len(described)
        skills_used = sum(by_role[key] / max(by_role.values()) for by_role in known) / len(known) if known else 0
        met, unmet, options = Counter(), Counter(), {}
        for listed, count in lists_by[key].items():
            for need, wanted in requirements(listed).items():
                if not wanted.isdisjoint(have):
                    met[need] += count
                else:
                    unmet[need] += count
                    # Only from unmet postings, so a skill the person has is never listed as missing.
                    chosen = options.setdefault(need, Counter())
                    for skill in wanted:
                        chosen[skill] += count
        essential = [need for need, count in ranked(unmet) if need not in met and count / len(described) >= ESSENTIAL]
        match = round(100 * (needs_met * skills_used) ** 0.5 * 0.7 ** len(essential))
        if match == 0:
            continue
        recent = []
        for posting in groups[key]:
            posted = posting.posted_at
            age = max(0, (moment - posted).days) if posted else None
            if (levels is not None and posting.level not in levels) or (age is not None and age > FRESH_DAYS):
                continue
            order = (met_share[posting.skills], -(age if age is not None else FRESH_DAYS), posting.id)
            recent.append((order, {
                "id": posting.id, "title": posting.title, "company": posting.company, "location": posting.location,
                "url": posting.url, "age_days": age, "remote_unconfirmed": posting.remote and not posting.in_india,
            }))
        recent.sort(key=lambda row: row[0], reverse=True)

        def label(need: str) -> str:
            """Name the most requested options, since "a cloud platform" alone gives nothing to learn."""
            return " or ".join(skill for skill, _ in ranked(options[need])[:2]) if need in _ALTERNATIVES else need

        def common(counts: Counter, limit: int) -> list[dict]:
            return [{"skill": label(need), "percent": round(100 * count / len(described))} for need, count in ranked(counts)[:limit] if count / len(described) >= COMMON]

        asked = asks[key]
        result.append({
            "key": key, "name": name, "match": match, "strength": strength(match), "needs_met": round(100 * needs_met), "skills_used": round(100 * skills_used), "postings": len(described),
            "have": [skill for skill in skills if skill in asked][:10], "missing": common(unmet, 4), "essential_missing": [label(need) for need in essential],
            "open_count": len(recent), "openings": [row for _, row in recent[:SHOWN_OPENINGS]], "feed_titles": titles,
        })
    result.sort(key=lambda role: (role["match"], role["open_count"]), reverse=True)
    return {"roles": result, "postings": sum(len(postings) for postings in described_by.values()), "fresh_days": FRESH_DAYS}
