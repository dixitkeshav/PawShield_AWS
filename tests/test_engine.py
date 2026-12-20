import unittest

from services.allocator.engine import greedy, preview


class EngineTest(unittest.TestCase):
    def test_ineligible_pairs_ties_and_unknown_reliability(self):
        case = dict(id="c", status="approved", count=1, species="dog",
                    task="kit", location=(26.9, 75.8), flags=["exposed"])
        resource = dict(id="kit", type="kit", species=["dog"], available=1,
                        capacity=1, location=case["location"])
        volunteer = dict(verified=True, tasks=["kit"], availability=1,
                         location=case["location"])
        volunteers = [dict(volunteer, id=key) for key in ("b", "a")]
        volunteers.append(dict(volunteer, id="missing", location=None))
        result = preview(case, [resource], volunteers, authorized=True)
        self.assertEqual([row["volunteer_id"] for row in result["ranked"]], ["a", "b"])
        self.assertEqual(result["ranked"][0]["components"]["reliability"], 0)
        self.assertEqual(result["rejected"][0]["volunteer_id"], "missing")
        self.assertEqual(len(greedy([case, dict(case, id="d")], [resource], volunteers)), 1)
        self.assertEqual(resource["available"], 1)
        self.assertFalse(preview(case, [resource], volunteers, authorized=False)["ranked"])
