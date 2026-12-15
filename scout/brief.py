import re
from collections import defaultdict
from datetime import date
from statistics import median, quantiles

from .models import Insight, MarketBrief, Source, State


AMOUNT = r"(\d+(?:,\d{2,3})*(?:\.\d+)?\s*[kK]?)"
UNIT = r"(year|annum|annual(?:ly)?|hour|hr|month|yr)"
PAY = re.compile(
    r"(?<!\w)(USD|GBP|INR|EUR|CAD|AUD|[$£₹€])\s*" + AMOUNT +
    r"(?:\s*(?:[-–—]|to)\s*(?:(USD|GBP|INR|EUR|CAD|AUD|[$£₹€])\s*)?" + AMOUNT +
    r")?\s*(?:(?:per|an?|/)\s*)?" + UNIT + r"\b", re.I,
)
LOCAL_DOLLARS = {"us": "USD", "ca": "CAD", "au": "AUD", "nz": "NZD", "sg": "SGD"}
ALIASES = {"postgres": "PostgreSQL", "postgresql": "PostgreSQL", "js": "JavaScript",
           "javascript": "JavaScript", "nodejs": "Node.js", "node.js": "Node.js",
           "k8s": "Kubernetes", "kubernetes": "Kubernetes"}


def annual_pay(job, country, currency):
    text = f"{job.title} {job.snippet}"
    symbols = {"$": LOCAL_DOLLARS.get(country), "£": "GBP", "₹": "INR", "€": "EUR"}
    matches = list(PAY.finditer(text))
    if len(matches) != 1:
        return None
    match = matches[0]
    first, lo_text, second, hi_text, unit = match.groups()
    # A one-sided bound is not a representative salary. The first currency can also
    # be outside the matched span in an abbreviated or mixed-currency range.
    prefix = text[:match.start()]
    if re.search(r"(?:up to|from|at least|starting at|bonus of|bonus:|[–—-])\s*$", prefix, re.I):
        return None
    if any(symbols.get(mark, mark.upper()) != currency for mark in [first, second or first]):
        return None

    def amount(raw):
        raw = raw.strip().lower().replace(",", "")
        return float(raw.removesuffix("k")) * (1000 if raw.endswith("k") else 1)

    low, high = amount(lo_text), amount(hi_text or lo_text)
    if not 0 < low <= high:
        return None
    multiplier = 2080 if unit.lower() in ("hour", "hr") else 12 if unit.lower() == "month" else 1
    return (low + high) * multiplier / 2


def insight(finding, ids, coverage=1.0):
    n = len(ids)
    confidence = "Low"
    if n >= 20 and coverage >= 0.5:
        confidence = "High"
    elif n >= 5 and coverage >= 0.2:
        confidence = "Medium"
    return Insight(finding=finding, confidence=confidence, posting_ids=list(ids))


def salary_caveat(sources):
    comparable = [source for source in sources.values() if source.annual_midpoint is not None]
    if len(comparable) < 5:
        return "Salary recommendation withheld. Fewer than five comparable pay observations."
    employers = {source.employer.strip().casefold() for source in comparable if source.employer.strip()}
    if len(employers) < 2:
        return "Salary recommendation withheld. Comparable pay needs evidence from at least two named employers."
    return None


def make_brief(state: State, target: int) -> MarketBrief:
    market = state["intake"]
    jobs = {k: state["postings"][k] for k, r in state["readings"].items() if r.relevant}
    n = len(jobs)
    sources = {}
    employers, skills = defaultdict(list), defaultdict(list)
    spellings, pay, recent, dated, disclosed = {}, {}, [], [], []
    as_of = date.fromisoformat(state["as_of"])
    for key, job in jobs.items():
        if job.company.strip():
            employers[job.company.strip().casefold()].append(key)
        if job.created:
            dated.append(key)
            if 0 <= (as_of - job.created.date()).days < 7:
                recent.append(key)
        for raw in state["readings"][key].skills:
            name = ALIASES.get(raw.casefold(), raw)
            label = spellings.setdefault(name.casefold(), name)
            if not skills[label] or skills[label][-1] != key:
                skills[label].append(key)
        value = annual_pay(job, market.country.lower(), market.currency.upper())
        if value is not None:
            pay[key] = value
        pay_match = PAY.search(f"{job.title} {job.snippet}")
        sources[key] = Source(url=job.url, title=job.title, employer=job.company,
                              posted=job.created.date().isoformat() if job.created else None,
                              skills=state["readings"][key].skills,
                              pay_excerpt=pay_match.group(0) if pay_match else None,
                              annual_midpoint=value, provider_marks_disclosed_pay=job.has_advertised_pay)
        if job.has_advertised_pay or pay_match:
            disclosed.append(key)

    notes = [*state["notes"], f"Original request: {state['request']}",
             f"As of {as_of}. Analysed {n} relevant ads from {len(state['readings'])} unique listings.",
             "Volume counts unique Adzuna IDs. Different IDs may describe the same vacancy.",
             "Skills and explicit pay are read from titles and listing snippets.",
             "Annualisation assumes 40 hours a week for 52 weeks, or 12 months. No currency conversion."]
    if n < target:
        notes.append(f"Sample fell below the target of {target}.")
    for q in state["history"]:
        notes.append(f"Searched {q.title} in {q.location} ({q.country}), preceding {q.days} days.")
    insights = [insight(f"{n} relevant ads in the retrieved sample.", jobs),
                insight(f"{len(recent)} ads posted in the past seven days among {len(dated)} dated ads.",
                        recent, len(dated) / max(n, 1))]
    for _, keys in sorted(employers.items(), key=lambda item: (-len(item[1]), item[0]))[:3]:
        insights.append(insight(f"{jobs[keys[0]].company} advertised {len(keys)} of {n} roles.", keys))
    ordered = sorted(skills, key=lambda skill: (-len(skills[skill]), skill.casefold()))[:5]
    for name in ordered:
        insights.append(insight(f"{name} appeared in {len(skills[name])} of {n} ads.", skills[name]))
    pay_coverage = (f"{len(disclosed)} of {n} ads disclosed pay ({len(disclosed) / n:.0%})."
                    if n else "Pay coverage: N/A (no relevant ads).")
    insights.append(insight(pay_coverage, disclosed))
    band = None
    caveat = salary_caveat(sources)
    if pay:
        values = list(pay.values())
        mid = round(median(values))
        finding = f"Median annual pay midpoint was {market.currency} {mid:,} (comparable postings: {len(pay)})."
        if len(values) >= 2:
            q1, _, q3 = quantiles(values, n=4, method="inclusive")
            finding += f" Middle 50%: {round(q1):,} to {round(q3):,}."
            if caveat is None:
                band = (round(q1), round(q3))
        insights.append(insight(finding, pay, len(pay) / max(n, 1)))
    if caveat:
        notes.append(caveat)
    if n < 5 or len(employers) < 2:
        outlook = "Competitive"
        if not n:
            limitation = "no relevant ads"
        elif n < 5:
            limitation = "fewer than five relevant ads"
        else:
            limitation = "fewer than two named employers"
        reason = f"Low confidence. This is a planning assumption because the sample contains {limitation}."
    elif len(employers) >= 10 and len(recent) >= 15:
        outlook, reason = "Hard to fill", f"{len(employers)} observed employers and {len(recent)} recent ads suggest hiring pressure."
    elif len(employers) >= 4 or len(recent) >= 5:
        outlook, reason = "Competitive", f"{len(employers)} observed employers and {len(recent)} recent ads indicate competing demand."
    else:
        outlook, reason = "Favourable", "Few competing employers and little recent advertising in this sample."
    notes.append("Outlook uses employer demand as a proxy. Applicant supply and time to hire are unobserved.")
    summary = (f"The search for {market.role} in {market.location} found {n} relevant ads "
               f"across {len(employers)} named employers. Comparable annual pay was available for {len(pay)} of {n}.")
    return MarketBrief(summary=summary, insights=insights, suggested_title=market.role,
                       annual_salary_band=band, currency=market.currency, top_skills=ordered,
                       outlook=outlook, outlook_reason=reason, run_notes=notes,
                       clarifications=state["answers"], sources=sources)


def markdown(brief: MarketBrief) -> str:
    lines = ["# Talent market brief", "", brief.summary, "", "## Findings", ""]
    for item in brief.insights:
        lines.append(f"- {item.finding} **{item.confidence}** · supporting ads: {item.count}")
    band = brief.annual_salary_band
    pay = f"{brief.currency} {band[0]:,}–{band[1]:,} annually" if band else "insufficient comparable pay"
    lines += ["", "## Recommendations", "", f"- Suggested title: {brief.suggested_title}",
              f"- Salary band: {pay}", f"- Lead skills: {', '.join(brief.top_skills) or 'insufficient evidence'}",
              "", f"**Hiring outlook — {brief.outlook}.** {brief.outlook_reason}", "", "## Run notes", ""]
    for answer in brief.clarifications:
        lines.append(f"- Asked: {' '.join(answer.questions)} Answer: {answer.answer}")
    lines.extend(f"- {note}" for note in brief.run_notes)
    lines += ["", "## Sources", "", "Jobs by Adzuna. The JSON lists supporting IDs for each finding.", ""]
    lines.extend(f"- [{key}]({source.url})" for key, source in brief.sources.items())
    return "\n".join(lines).rstrip() + "\n"
