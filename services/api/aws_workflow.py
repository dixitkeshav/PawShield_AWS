"""Cloud case workflow on DynamoDB. Assignment balance writes use aws_inventory."""
import json
import os
import time
from decimal import Decimal
from pathlib import Path
from secrets import token_urlsafe
from uuid import uuid4

from services.allocator.engine import preview, urgency
from services.api.aws_inventory import Conflict, change

RESOURCE = {"id":"jaipur-kit", "type":"kit", "species":["dog", "cat"],
            "capacity":8, "location":[26.917, 75.803]}
PHOTO_TYPES = {"image/jpeg", "image/png", "image/webp"}
MAX_PHOTO_BYTES = 5 * 1024 * 1024
CLOSED = {"cancelled", "declined", "expired"}


class Missing(Exception):
    pass


class Workflow:
    def __init__(self, client, table, bucket=None, s3=None):
        from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
        self.client, self.table, self.bucket, self.s3 = client, table, bucket, s3
        self.serializer, self.deserializer = TypeSerializer(), TypeDeserializer()

    def encode(self, item):
        return {name: self.serializer.serialize(value) for name, value in item.items()}

    def decode(self, item):
        return {name: self.deserializer.deserialize(value) for name, value in item.items()}

    def get(self, pk):
        response = self.client.get_item(TableName=self.table, Key=self.encode({"pk":pk}),
                                        ConsistentRead=True)
        return self.decode(response.get("Item", {}))

    def list(self, scope):
        request = dict(TableName=self.table, IndexName="ByScope",
                       KeyConditionExpression="#scope = :scope",
                       ExpressionAttributeNames={"#scope":"scope"},
                       ExpressionAttributeValues=self.encode({":scope":scope}),
                       ScanIndexForward=False)
        while True:
            page = self.client.query(**request)
            yield from map(self.decode, page["Items"])
            if "LastEvaluatedKey" not in page:
                return
            request["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def create(self, item):
        self.client.put_item(TableName=self.table, Item=self.encode(item),
                             ConditionExpression="attribute_not_exists(pk)")

    def case(self, case_id):
        case = self.get("CASE#" + case_id)
        if not case:
            raise Missing("Case not found")
        case["status"] = case["state"]
        if case.get("offer_id"):
            assignment = self.get("ASSIGNMENT#" + case["offer_id"])
            state = assignment.get("status")
            if state == "offered" and assignment["expires_at"] <= time.time():
                state = "expired"
            if state and state not in CLOSED:
                case["status"] = state
        return case

    def report(self, body):
        from services.api.models import Report
        data = Report.model_validate(body)
        key = token_urlsafe(18)
        item = data.model_dump(exclude={"latitude", "longitude"})
        item.update(pk="CASE#"+key, id=key, scope="CASES", sort=f"{time.time_ns():020d}#{key}",
                    state="new", urgency=urgency(data.flags), task="kit",
                    location=[Decimal(str(data.latitude)),Decimal(str(data.longitude))])
        self.create(item)
        return {"id":key, "status":"new"}

    def review(self, case_id, body, actor):
        from services.api.models import Review
        status = Review.model_validate(body).status
        self.case(case_id)
        try:
            self.client.transact_write_items(TransactItems=[
                {"Update": dict(TableName=self.table, Key=self.encode({"pk":"CASE#"+case_id}),
                                UpdateExpression="SET #state=:next",
                                ConditionExpression="#state=:new",
                                ExpressionAttributeNames={"#state":"state"},
                                ExpressionAttributeValues=self.encode({":next":status, ":new":"new"}))},
                {"Put":dict(TableName=self.table, Item=self.encode(
                    {"pk":f"CASE-EVENT#{case_id}#review", "actor":actor, "action":status,
                     "occurred_at":int(time.time())}), ConditionExpression="attribute_not_exists(pk)")},
            ])
        except self.client.exceptions.TransactionCanceledException as error:
            self.handle_cancel(error)
        return {"id":case_id, "status":status}

    def handle_cancel(self, error):
        if any(row.get("Code") in {"ConditionalCheckFailed", "TransactionConflict"}
               for row in error.response.get("CancellationReasons", [])):
            raise Conflict("Workflow changed concurrently") from error
        raise error

    def stock(self):
        item = self.get("RESOURCE#"+RESOURCE["id"])
        return {**RESOURCE, "available":int(item.get("available", 0)),
                "reserved":int(item.get("reserved", 0))}

    def volunteers(self):
        for row in self.list("VOLUNTEERS"):
            yield {**row, "availability":float(row["availability"]),
                   "reliability":float(row["reliability"]) if row.get("reliability") is not None else None,
                   "location":list(map(float,row["location"])) if row.get("location") else None}

    def matches(self, case):
        case = {**case, "location":list(map(float, case["location"])), "count":int(case["count"])}
        return preview(case, [self.stock()], list(self.volunteers()), authorized=True)

    def evidence_assignment(self, key, actor=None):
        assignment = self.get("ASSIGNMENT#" + key)
        if not assignment or (actor is not None and assignment["volunteer_id"] != actor):
            raise Missing("Assignment not found")
        return assignment

    def presign(self, assignment_id, content_type, actor):
        assignment = self.evidence_assignment(assignment_id, actor)
        if assignment["status"] != "accepted":
            raise Conflict("Assignment is not accepting evidence")
        if content_type not in PHOTO_TYPES:
            raise ValueError("Unsupported evidence format")
        key = f"evidence/{assignment_id}/{uuid4().hex}"
        fields = {"Content-Type": content_type}
        upload = self.s3.generate_presigned_post(
            self.bucket, key, Fields=fields,
            Conditions=[["content-length-range", 1, MAX_PHOTO_BYTES], fields],
            ExpiresIn=180,
        )
        return {"object_key":key, **upload}

    def validate_evidence(self, assignment_id, actor, object_key):
        from botocore.exceptions import ClientError
        from re import fullmatch
        self.evidence_assignment(assignment_id, actor)
        prefix = f"evidence/{assignment_id}/"
        if not isinstance(object_key, str) or not object_key.startswith(prefix) or not fullmatch(
            r"[0-9a-f]{32}", object_key[len(prefix):]
        ):
            raise ValueError("Evidence does not belong to this assignment")
        try:
            item = self.s3.head_object(Bucket=self.bucket, Key=object_key)
        except ClientError as error:
            if error.response["Error"]["Code"] in {"403", "404", "AccessDenied", "NotFound"}:
                raise Missing("Upload the evidence photo before submitting") from error
            raise
        if item["ContentType"] not in PHOTO_TYPES or not 0 < item["ContentLength"] <= MAX_PHOTO_BYTES:
            raise ValueError("Unsupported evidence file")
        return item.get("VersionId")

    def offer(self, case, actor, resource_id=None, volunteer_id=None):
        options = self.matches(case)["ranked"]
        pick = next((p for p in options if (resource_id is None or p["resource_id"] == resource_id)
                     and (volunteer_id is None or p["volunteer_id"] == volunteer_id)), None)
        if not pick:
            raise Conflict("No feasible match or an assignment is already active")
        key = token_urlsafe(18)
        now = int(time.time())
        item = {**pick, "pk":"ASSIGNMENT#"+key, "id":key, "case_id":case["id"],
                "area":case["area"], "status":"offered", "expires_at":now+900,
                "scope":"VOLUNTEER#"+pick["volunteer_id"], "sort":f"{time.time_ns():020d}#{key}"}
        for field in ("components", "score", "distance_km", "notes"):
            del item[field]
        values = {":approved":"approved", ":next":key}
        condition = "#state=:approved AND attribute_not_exists(offer_id)"
        writes = []
        if case.get("offer_id"):
            previous = case["offer_id"]
            values[":old"] = previous
            condition = "#state=:approved AND offer_id=:old"
            writes.append({"ConditionCheck":dict(
                TableName=self.table, Key=self.encode({"pk":"ASSIGNMENT#"+previous}),
                ConditionExpression="#status IN (:declined,:cancelled,:expired) OR (#status=:offered AND expires_at<=:now)",
                ExpressionAttributeNames={"#status":"status"},
                ExpressionAttributeValues=self.encode({":declined":"declined",":cancelled":"cancelled",
                                                       ":expired":"expired",":offered":"offered",":now":now}))})
        writes.extend([
            {"Update":dict(TableName=self.table, Key=self.encode({"pk":"CASE#"+case["id"]}),
                           UpdateExpression="SET offer_id=:next", ConditionExpression=condition,
                           ExpressionAttributeNames={"#state":"state"},
                           ExpressionAttributeValues=self.encode(values))},
            {"Put":dict(TableName=self.table, Item=self.encode(item),
                        ConditionExpression="attribute_not_exists(pk)")},
            {"Put":dict(TableName=self.table, Item=self.encode(
                {"pk":f"EVENT#{key}#offer","actor":actor,"action":"offer","occurred_at":now}),
                ConditionExpression="attribute_not_exists(pk)")},
        ])
        try:
            self.client.transact_write_items(TransactItems=writes, ClientRequestToken=uuid4().hex)
        except self.client.exceptions.TransactionCanceledException as error:
            self.handle_cancel(error)
        return {"id":key,"status":"offered","expires_at":now+900}


def dispatch(workflow, method, path, claims, body):
    parts = path.strip("/").split("/")
    groups = claims.get("cognito:groups", "")
    if isinstance(groups, str):
        groups = groups.strip("[]").replace('"', "").replace("'", "").replace(",", " ").split()
    actor = claims.get("sub")
    if method == "POST" and parts == ["api", "cases"]:
        return 201, workflow.report(body)
    if method == "GET" and len(parts) == 3 and parts[:2] == ["api", "cases"]:
        case = workflow.case(parts[2])
        return 200, {"id":case["id"], "status":case["status"]}

    def require(role):
        if not actor or role not in groups:
            raise PermissionError("This action requires the appropriate account")

    if method == "GET" and parts == ["api", "assignments"] and "coordinator" not in groups:
        require("volunteer")
        return 200, [{k:v for k,v in row.items() if k in
                      {"id","status","expires_at","area","notes","case_id"}}
                     for row in workflow.list("VOLUNTEER#"+actor)]
    if method == "POST" and parts == ["api","uploads","presign"]:
        require("volunteer")
        key = body.get("assignment_id")
        if not isinstance(key, str):
            raise ValueError("Assignment ID is required")
        return 200, workflow.presign(key, body.get("content_type"), actor)
    if method == "GET" and len(parts) == 4 and parts[:2] == ["api","evidence"] and parts[3] == "download":
        require("coordinator")
        item = workflow.evidence_assignment(parts[2])
        if not item.get("object_key"):
            raise Missing("Assignment has no photo evidence")
        return 200, {"url":workflow.s3.generate_presigned_url(
            "get_object", Params={"Bucket":workflow.bucket,"Key":item["object_key"],
                                  "ResponseContentDisposition":"attachment",
                                  **({"VersionId":item["object_version"]} if item.get("object_version") else {})}, ExpiresIn=180)}
    if method == "POST" and len(parts) == 4 and parts[:2] == ["api","assignments"]:
        key, action = parts[2:]
        privileged = action in {"verify","cancel"}
        require("coordinator" if privileged else "volunteer")
        object_key = body.get("object_key") if action == "complete" else None
        version = workflow.validate_evidence(key, actor, object_key) if object_key is not None else None
        status = change(workflow.client, workflow.table, key, actor, action,
                        coordinator=privileged, notes=body.get("notes"), object_key=object_key, object_version=version)
        return 200, {"id":key,"status":status}

    require("coordinator")
    if method == "PATCH" and len(parts) == 4 and parts[:2] == ["api","cases"] and parts[3] == "review":
        return 200, workflow.review(parts[2], body, actor)
    if method == "POST" and parts in (["api","matches","preview"], ["api","assignments"]):
        case_id = body.get("case_id")
        if not isinstance(case_id, str) or not case_id:
            raise ValueError("Case ID is required")
        case = workflow.case(case_id)
        if parts[-1] == "preview":
            return 200, workflow.matches(case)
        return 201, workflow.offer(case, actor, body.get("resource_id"), body.get("volunteer_id"))
    if method == "GET" and parts == ["api","resources"]:
        return 200, [workflow.stock()]
    if method == "GET" and parts in (["api","cases"],["api","dashboard","metrics"],["api","assignments"]):
        cases = [workflow.case(item["id"]) for item in workflow.list("CASES")]
        if parts[-1] == "cases":
            return 200, [{k:v for k,v in row.items() if k not in {"pk","scope","sort","location","state"}}
                         for row in cases]
        if parts[-1] == "assignments":
            return 200, [workflow.get("ASSIGNMENT#"+row["offer_id"]) for row in cases if row.get("offer_id")]
        return 200, {state:sum(row["status"] == state for row in cases) for state in
                     ("new","approved","offered","accepted","pending_verification","completed")}
    raise Missing("Route not found")


def handler(event, context):
    import boto3
    from botocore.config import Config

    method = event["requestContext"]["http"]["method"]
    path = event["rawPath"]
    if method == "GET" and path == "/":
        html = (Path(__file__).resolve().parents[2] / "apps/web/index.html").read_text()
        auth = {"clientId": os.environ["COGNITO_CLIENT_ID"],
                "loginUrl": os.environ["COGNITO_LOGIN_URL"]}
        html = html.replace("<script>", f"<script>window.PAWSHIELD_AUTH={json.dumps(auth)};</script><script>", 1)
        return {"statusCode":200,"headers":{"content-type":"text/html; charset=utf-8",
                                            "cache-control":"no-store",
                                            "x-content-type-options":"nosniff"},"body":html}
    if method == "GET" and path == "/api/health":
        return {"statusCode":200,"headers":{"content-type":"application/json"},
                "body":json.dumps({"status":"ok","mode":"aws"})}
    claims = event["requestContext"].get("authorizer", {}).get("jwt", {}).get("claims", {})
    region = os.environ["AWS_REGION"]
    s3 = boto3.client("s3", endpoint_url=f"https://s3.{region}.amazonaws.com",
                      config=Config(signature_version="s3v4", s3={"addressing_style":"virtual"}))
    workflow = Workflow(boto3.client("dynamodb"), os.environ["TABLE_NAME"],
                        os.environ["EVIDENCE_BUCKET"], s3)
    try:
        body = json.loads(event.get("body") or "{}")
        if not isinstance(body, dict):
            raise ValueError("Expected a JSON object")
        code, result = dispatch(workflow, method, path, claims, body)
    except (Conflict, PermissionError, Missing, ValueError) as error:
        code = {Conflict:409, PermissionError:403, Missing:404}.get(type(error), 422)
        result = {"detail":"Invalid request fields" if code == 422 else str(error)}
    return {"statusCode":code,"headers":{"content-type":"application/json","cache-control":"no-store"},
            "body":json.dumps(result, default=lambda value: int(value) if value == int(value) else float(value))}
