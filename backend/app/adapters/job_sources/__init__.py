"""Multi-source job ingestion adapters."""

from app.adapters.job_sources.ashby_api import AshbyAPIAdapter, load_ashby_orgs
from app.adapters.job_sources.indian_city_hubs import CITY_HUBS, CityHub, IndianCityHubsAdapter

__all__ = ["AshbyAPIAdapter", "CITY_HUBS", "CityHub", "IndianCityHubsAdapter", "load_ashby_orgs"]
