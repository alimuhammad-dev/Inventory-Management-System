from fastapi.testclient import TestClient

from inventory_os.main import app

client = TestClient(app)
r1 = client.get("/health/live")
print("live:", r1.status_code, r1.json())
r2 = client.get("/health/ready")
print("ready:", r2.status_code, r2.json())