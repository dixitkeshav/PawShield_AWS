from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fastapi.testclient import TestClient
from services.api import main


class WorkflowTest(unittest.TestCase):
    def test_report_to_verified_delivery(self):
        coordinator = {"X-Demo-Actor": "demo-coordinator"}
        volunteer = {"X-Demo-Actor": "demo-volunteer"}
        previous = main.DB
        self.addCleanup(setattr, main, "DB", previous)
        with TemporaryDirectory() as directory:
            main.DB = str(Path(directory) / "flow.sqlite")
            with TestClient(main.app) as client:
                def request(method, path, code=200, **kwargs):
                    response = client.request(method, "/api/" + path, **kwargs)
                    self.assertEqual(response.status_code, code, response.text)
                    return response.json()

                data = dict(species="dog", area="Fictional Jaipur", count=1,
                            latitude=26.918, longitude=75.805, flags=["wet"])
                case = request("POST", "cases", 201, json=data)["id"]
                self.assertEqual(request("GET", f"cases/{case}"), {"id": case, "status": "new"})
                self.assertEqual(request("GET", "cases", headers=coordinator)[0]["id"], case)
                request("PATCH", f"cases/{case}/review", headers=coordinator, json={"status":"approved"})
                result = request("POST", "matches/preview", headers=coordinator, json={"case_id":case})
                self.assertEqual(len(result["ranked"]), 1)
                offer = request("POST", "assignments", 201, headers=coordinator, json={"case_id":case})["id"]
                self.assertEqual(request("GET", "resources", headers=coordinator)[0]["available"], 8)
                request("POST", f"assignments/{offer}/accept", 403, headers=coordinator)
                request("POST", f"assignments/{offer}/accept", headers=volunteer)
                self.assertEqual(request("GET", "resources", headers=coordinator)[0]["reserved"], 1)
                request("POST", f"assignments/{offer}/complete", headers=volunteer, json={"notes":"Kit delivered."})
                self.assertEqual(request("GET", "assignments", headers=coordinator)[0]["notes"], "Kit delivered.")
                request("POST", f"assignments/{offer}/verify", headers=coordinator)
                request("POST", f"assignments/{offer}/verify", headers=coordinator)
                self.assertEqual(request("GET", "dashboard/metrics", headers=coordinator)["completed"], 1)
                stock = request("GET", "resources", headers=coordinator)[0]
                self.assertEqual((stock["available"], stock["reserved"]), (7, 0))
            with TestClient(main.app) as client:
                self.assertEqual(client.get(f"/api/cases/{case}").json()["status"], "completed")
