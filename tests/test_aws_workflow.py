import unittest

try:
    import boto3
    from moto import mock_aws
except ImportError:
    boto3 = None

from services.api.aws_inventory import Conflict
from services.api.aws_workflow import Workflow, dispatch


@unittest.skipUnless(boto3, "Install the AWS test requirements to run this suite")
class AwsWorkflowTest(unittest.TestCase):
    def test_report_to_verified_delivery(self):
        with mock_aws():
            client = boto3.client("dynamodb", region_name="ap-south-1")
            client.create_table(
                TableName="workflow", BillingMode="PAY_PER_REQUEST",
                AttributeDefinitions=[{"AttributeName":name,"AttributeType":"S"}
                                      for name in ("pk","scope","sort")],
                KeySchema=[{"AttributeName":"pk","KeyType":"HASH"}],
                GlobalSecondaryIndexes=[{"IndexName":"ByScope",
                                         "KeySchema":[{"AttributeName":"scope","KeyType":"HASH"},
                                                      {"AttributeName":"sort","KeyType":"RANGE"}],
                                         "Projection":{"ProjectionType":"ALL"}}],
            )
            s3 = boto3.client("s3", region_name="ap-south-1")
            bucket = "pawshield-test-evidence"
            s3.create_bucket(Bucket=bucket, CreateBucketConfiguration={"LocationConstraint":"ap-south-1"})
            workflow = Workflow(client, "workflow", bucket, s3)
            workflow.create(dict(pk="RESOURCE#jaipur-kit", available=1, reserved=0))
            workflow.create(dict(pk="VOLUNTEER#volunteer", scope="VOLUNTEERS", sort="volunteer",
                                 id="volunteer", verified=True, tasks=["kit"], availability=1,
                                 location=[26,75]))
            coordinator = {"sub":"coord","cognito:groups":"[coordinator]"}
            volunteer = {"sub":"volunteer","cognito:groups":"[volunteer]"}
            stranger = {"sub":"stranger","cognito:groups":"[volunteer]"}

            def call(method, route, actor=None, **body):
                return dispatch(workflow, method, "/api/"+route, actor or {}, body)[1]

            call("PUT","volunteers/profile",volunteer,display_name="Demo volunteer",
                 latitude=26.919,longitude=75.806,contact="volunteer@example.com",share_contact=True)
            self.assertEqual(call("GET","volunteers/profile",volunteer)["display_name"], "Demo volunteer")

            def make_offer():
                report = call("POST","cases", species="dog", area="Fictional Jaipur", count=1,
                              latitude=26.917, longitude=75.803, requested_help="shelter_kit")
                case = report["id"]
                proof = {"reporter_access":report["reporter_access"]}
                with self.assertRaises(PermissionError):
                    call("POST",f"cases/{case}/contact",reporter_access="bad")
                self.assertEqual(call("POST",f"cases/{case}/contact",**proof), {})
                photo = call("POST",f"cases/{case}/photo-upload",content_type="image/png",**proof)
                s3.put_object(Bucket=bucket,Key=photo["object_key"],Body=b"fixture",ContentType="image/png")
                self.assertEqual(call("POST",f"cases/{case}/photo",object_key=photo["object_key"],**proof), {"attached":True})
                self.assertIn("url",call("GET",f"cases/{case}/photo",coordinator))
                self.assertNotIn("reporter_access_hash",call("GET","cases",coordinator)[0])
                self.assertEqual(call("GET", "cases/"+case), {"id":case,"status":"new"})
                call("PATCH", "cases/"+case+"/review", coordinator, status="approved")
                pairing = call("POST","matches/preview",coordinator,case_id=case)
                self.assertEqual(pairing["ranked"][0]["volunteer_id"], "volunteer")
                return case, call("POST","assignments",coordinator,case_id=case)["id"], proof

            # Move the fictional volunteer near the kit. No real coordinates are required.
            client.update_item(TableName="workflow",Key=workflow.encode({"pk":"VOLUNTEER#volunteer"}),
                               UpdateExpression="SET #loc=:value",
                               ExpressionAttributeNames={"#loc":"location"},
                               ExpressionAttributeValues={":value":{"L":[{"N":"26.919"},{"N":"75.806"}]}})
            case, offer, proof = make_offer()
            _, other, _ = make_offer()
            self.assertEqual(workflow.stock()["available"], 1)
            with self.assertRaises(PermissionError):
                call("POST",f"assignments/{offer}/accept",stranger)
            call("POST",f"assignments/{offer}/accept",volunteer)
            self.assertEqual(call("POST",f"cases/{case}/contact",**proof)["contact"], "volunteer@example.com")
            with self.assertRaises(Conflict):
                call("POST",f"assignments/{other}/accept",volunteer)
            call("POST",f"assignments/{offer}/accept",volunteer)
            upload = call("POST","uploads/presign",volunteer,assignment_id=offer,content_type="image/png")
            s3.put_object(Bucket=bucket,Key=upload["object_key"],Body=b"fixture",ContentType="image/png")
            call("POST",f"assignments/{offer}/complete",volunteer,notes="Kit delivered.",
                 object_key=upload["object_key"])
            self.assertIn("url",call("GET",f"evidence/{offer}/download",coordinator))
            call("POST",f"assignments/{offer}/verify",coordinator)
            call("POST",f"assignments/{offer}/verify",coordinator)
            self.assertEqual(call("GET","cases/"+case)["status"], "completed")
            self.assertEqual(call("POST",f"cases/{case}/contact",**proof), {})
            self.assertEqual(call("GET","dashboard/metrics",coordinator)["completed"], 1)
            stock = workflow.stock()
            self.assertEqual((stock["available"],stock["reserved"]), (0,0))
