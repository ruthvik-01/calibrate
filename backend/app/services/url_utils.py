"""UTM parameter stripping for URL deduplication."""

import re
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse


def strip_utm(url: str) -> str:
    """Strip UTM tracking parameters from a URL for deduplication.

    Returns the canonical URL without utm_* query parameters.
    """
    if not url:
        return url

    parsed = urlparse(url)
    params = parse_qs(parsed.query, keep_blank_values=True)

    # Remove utm_* parameters
    canonical_params = {
        k: v for k, v in params.items() if not k.startswith("utm_")
    }

    # Rebuild URL
    canonical_query = urlencode(canonical_params, doseq=True)
    canonical = urlunparse((
        parsed.scheme,
        parsed.netloc,
        parsed.path,
        parsed.params,
        canonical_query,
        parsed.fragment
    ))

    return canonical