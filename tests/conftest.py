import os
import tempfile

# Tests never touch real services or the developer's database.
os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["MOCK_KIPPS"] = "true"
os.environ["ANTHROPIC_API_KEY"] = ""
os.environ["SYNC_CONTACTS_ON_START"] = "false"
os.environ["FORECAST_MODEL"] = "median"
os.environ["WARM_SIMULATIONS"] = "false"
for k in ("RAZORPAY_KEY_ID", "RAZORPAY_KEY_SECRET", "RAZORPAY_WEBHOOK_SECRET", "KIPPS_API_KEY", "KIPPS_SEND_ALLOWLIST"):
    os.environ[k] = ""

import pytest  # noqa: E402


@pytest.fixture
def km():
    from khatamind.brain import Brain
    from khatamind.config import Settings
    from khatamind.db import DB
    from khatamind.engine import KhataMind
    from khatamind.kipps import MockKipps
    from khatamind.seed import seed
    s = Settings()
    s.anthropic_api_key = ""
    s.mock_kipps = True
    s.time_scale = 3600
    db = DB()
    seed(db)
    return KhataMind(s, db, MockKipps(s), Brain(s))
