import time
import unittest
from unittest.mock import Mock

from services.api.aws_inventory import change


class AwsInventoryTest(unittest.TestCase):
    def test_accept_uses_distinct_conditional_writes_and_durable_retry(self):
        client = Mock()
        assignment = dict(status={"S": "offered"}, volunteer_id={"S": "volunteer-1"},
                          expires_at={"N": str(int(time.time()) + 60)}, quantity={"N": "1"},
                          resource_id={"S": "kit"})
        client.get_item.side_effect = [{"Item": assignment}, {}]
        self.assertEqual(change(client, "test", "offer-1", "volunteer-1", "accept"), "accepted")
        request = client.transact_write_items.call_args.kwargs
        offer, event, stock = request["TransactItems"]
        self.assertEqual(offer["Update"]["Key"]["pk"]["S"], "ASSIGNMENT#offer-1")
        self.assertIn("expires_at > :now", offer["Update"]["ConditionExpression"])
        self.assertIn("volunteer_id = :actor", offer["Update"]["ConditionExpression"])
        self.assertEqual(event["Put"]["Item"]["pk"]["S"], "EVENT#offer-1#accept")
        self.assertEqual(stock["Update"]["Key"]["pk"]["S"], "RESOURCE#kit")
        self.assertEqual(stock["Update"]["ConditionExpression"], "available >= :q")
        assignment["status"]["S"] = "accepted"
        client.get_item.side_effect = [{"Item": assignment}, {"Item": {"actor": {"S": "volunteer-1"}}}]
        self.assertEqual(change(client, "test", "offer-1", "volunteer-1", "accept"), "accepted")
        client.transact_write_items.assert_called_once()
