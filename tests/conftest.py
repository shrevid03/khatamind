import os
import tempfile

# Tests never touch real services or the developer's database.
os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["MOCK_KIPPS"] = "true"
os.environ["ANTHROPIC_API_KEY"] = ""
os.environ["SYNC_CONTACTS_ON_START"] = "false"
os.environ["FORECAST_MODEL"] = "median"
