"""Run database fixtures in isolated schemas of the dedicated test database."""
import os
import sys
from sqlalchemy.engine import make_url

if __name__ == "__main__":
    import pytest
    target = os.environ.get("CALIBRATE_TEST_DATABASE_URL")
    if not target:
        raise SystemExit("Set CALIBRATE_TEST_DATABASE_URL to a dedicated calibrate_test_ database.")
    url = make_url(target)
    if url.get_backend_name() != "postgresql" or not (url.database or "").startswith("calibrate_test_"):
        raise SystemExit("Refusing tests outside a dedicated PostgreSQL calibrate_test_ database.")
    raise SystemExit(pytest.main(["-q", "--tb=short", "-p", "no:cacheprovider", *sys.argv[1:]]))
