import json
import os
from datetime import datetime
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import urlopen

from langchain.tools import tool
from pydantic import BaseModel, Field, HttpUrl, ValidationError, field_validator


class SearchError(Exception):
    """Safe to display even when the provider embeds credentials in the URL."""


class Posting(BaseModel):
    id: str = Field(min_length=1)
    url: str
    title: str = Field(min_length=1)
    company: str = ""
    location: str = ""
    created: datetime | None = None
    snippet: str = ""
    has_advertised_pay: bool = False

    @field_validator("url")
    @classmethod
    def source_url(cls, value: str) -> str:
        url = urlsplit(str(HttpUrl(value)))
        # Adzuna places the application ID in utm_source on its listing links.
        query = [(k, v) for k, v in parse_qsl(url.query, keep_blank_values=True)
                 if not k.lower().startswith("utm_") and k.lower() not in {"app_id", "app_key"}]
        return urlunsplit(url._replace(query=urlencode(query)))


class Page(BaseModel):
    postings: list[Posting]
    skipped: int


def parse_page(payload: dict) -> Page:
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise SearchError("Adzuna returned an unreadable results page.")
    postings = []
    for row in payload["results"]:
        try:
            posted = row.get("created")
            try:
                created = datetime.fromisoformat(posted.replace("Z", "+00:00")) if posted else None
            except (ValueError, AttributeError):
                created = None
            pay = row.get("salary_is_predicted") in (0, "0") and any(
                isinstance(row.get(k), (float, int)) and row[k] > 0
                for k in ("salary_min", "salary_max")
            )
            postings.append(Posting(
                id=row["id"], url=row["redirect_url"], title=row["title"],
                company=(row.get("company") or {}).get("display_name") or "",
                location=(row.get("location") or {}).get("display_name") or "",
                created=created, snippet=(row.get("description") or "")[:1800],
                has_advertised_pay=pay,
            ))
        except (KeyError, TypeError, AttributeError, ValidationError):
            continue
    if payload["results"] and not postings:
        raise SearchError("Adzuna returned listings without usable identifiers or links.")
    return Page(postings=postings, skipped=len(payload["results"]) - len(postings))


@tool
def search_jobs(title: str, location: str, country: str, days: int) -> dict:
    """Fetch one page of up to 50 Adzuna listings for a title, place, country code and lookback in days."""
    if not (country.isascii() and country.isalpha() and len(country) == 2 and 1 <= days <= 90):
        raise SearchError("Invalid country code or date window.")
    params = urlencode({
        "app_id": os.environ["ADZUNA_APP_ID"], "app_key": os.environ["ADZUNA_APP_KEY"],
        "what": title, "where": location, "max_days_old": days, "results_per_page": 50,
    })
    url = f"https://api.adzuna.com/v1/api/jobs/{country}/search/1?{params}"
    try:
        with urlopen(url, timeout=15) as response:
            return parse_page(json.load(response)).model_dump(mode="json")
    except HTTPError as error:
        message = "quota or rate limit reached" if error.code == 429 else "request failed"
        raise SearchError(f"Adzuna {message} (HTTP {error.code}).") from None
    except (URLError, TimeoutError, OSError, ValueError) as error:
        raise SearchError(f"Could not read the Adzuna response ({type(error).__name__}).") from None
