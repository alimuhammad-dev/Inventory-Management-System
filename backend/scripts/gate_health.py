from fastapi.testclient import TestClient

from inventory_os.main import app

client = TestClient(app)
live = client.get("/health/live")
ready = client.get("/health/ready")
print(f"live={live.status_code} {live.json()}")
print(f"ready={ready.status_code} {ready.json()}")
assert live.status_code == 200
assert ready.status_code == 200 and ready.json()["db"] == "up"
print("HEALTH-GATE-OK")