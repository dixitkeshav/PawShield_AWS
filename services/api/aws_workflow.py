"""Cloud case workflow on DynamoDB. Assignment balance writes use aws_inventory."""
from hashlib import sha256
from hmac import compare_digest
import json
import os
import time
from decimal import Decimal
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
        access = token_urlsafe(24)
        item["reporter_access_hash"] = sha256(access.encode()).hexdigest()
        self.create(item)
        return {"id":key, "status":"new", "reporter_access":access}

    def reporter_access(self, case_id, supplied):
        case = self.case(case_id)
        expected = case.get("reporter_access_hash")
        if not expected or not isinstance(supplied, str) or not compare_digest(
            expected, sha256(supplied.encode()).hexdigest()
        ):
            raise PermissionError("Reporter access is required")
        return case

    def reporter_contact(self, case):
        if case["status"] not in {"accepted", "pending_verification"}:
            return {}
        assignment = self.get("ASSIGNMENT#" + case["offer_id"])
        profile = self.get("VOLUNTEER#" + assignment["volunteer_id"])
        if not profile.get("share_contact") or not profile.get("contact"):
            return {}
        return {"name":profile.get("display_name") or "Assigned volunteer", "contact":profile["contact"]}

    def volunteer_state(self, profile):
        return profile.get("approval", "approved" if profile.get("verified") else "pending")

    def review_volunteer(self, volunteer_id, decision, actor):
        if decision not in ("approved", "suspended"):
            raise ValueError("Choose approval or suspension")
        profile_key = "VOLUNTEER#" + volunteer_id
        if not self.get(profile_key):
            raise Missing("Volunteer profile not found")
        self.client.transact_write_items(TransactItems=[
            {"Update":dict(TableName=self.table,Key=self.encode({"pk":profile_key}),
                           UpdateExpression="SET approval=:decision",
                           ConditionExpression="attribute_exists(pk)",
                           ExpressionAttributeValues=self.encode({":decision":decision}))},
            {"Put":dict(TableName=self.table,Item=self.encode(
                {"pk":f"VOLUNTEER-EVENT#{volunteer_id}#{uuid4().hex}","actor":actor,
                 "action":decision,"occurred_at":int(time.time())}),
                ConditionExpression="attribute_not_exists(pk)")},
        ])
        return {"id":volunteer_id,"approval":decision}

    def request_update(self, case):
        if not case.get("offer_id"):
            return {"status":case["status"]}
        assignment = self.get("ASSIGNMENT#" + case["offer_id"])
        state = assignment.get("status")
        if state == "offered" and assignment["expires_at"] <= time.time():
            state = "expired"
        result = {"status":case["status"],"assignment_status":state}
        if state in {"pending_verification","completed"} and assignment.get("notes"):
            result["notes"] = assignment["notes"]
        return result

    def save_profile(self, actor, body, verified):
        from services.api.models import VolunteerProfile
        data = VolunteerProfile.model_validate(body)
        profile = self.get("VOLUNTEER#" + actor)
        fields = {
            "scope":"VOLUNTEERS", "sort":actor, "id":actor, "verified":verified,
            "tasks":profile.get("tasks", ["kit"]), "availability":int(data.available),
            "location":[Decimal(str(data.latitude)), Decimal(str(data.longitude))],
            "display_name":data.display_name.strip(), "contact":data.contact.strip(),
            "share_contact":data.share_contact,
        }
        if len(fields["display_name"]) < 2 or (data.share_contact and not fields["contact"]):
            raise ValueError("Volunteer name and a valid contact are required")
        self.client.update_item(
            TableName=self.table, Key=self.encode({"pk":"VOLUNTEER#" + actor}),
            UpdateExpression="SET " + ", ".join(f"#f{i}=:v{i}" for i in range(len(fields))),
            ExpressionAttributeNames={f"#f{i}":name for i,name in enumerate(fields)},
            ExpressionAttributeValues=self.encode({f":v{i}":value for i,value in enumerate(fields.values())}),
        )
        return {"verified":self.volunteer_state(self.get("VOLUNTEER#" + actor)) == "approved"}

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
            yield {**row, "verified":self.volunteer_state(row) == "approved",
                   "availability":float(row["availability"]),
                   "reliability":float(row["reliability"]) if row.get("reliability") is not None else None,
                   "location":list(map(float,row["location"])) if row.get("location") else None}

    def matches(self, case):
        help_requested = case.get("requested_help", "unsure")
        task = help_requested if help_requested in {"food_water", "welfare_check"} else case["task"]
        case = {**case, "task":task, "location":list(map(float, case["location"])), "count":int(case["count"])}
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
        return self.presign_photo(f"evidence/{assignment_id}/", content_type)

    def presign_photo(self, prefix, content_type):
        if not isinstance(content_type, str) or content_type not in PHOTO_TYPES:
            raise ValueError("Unsupported evidence format")
        key = f"{prefix}{uuid4().hex}"
        fields = {"Content-Type": content_type}
        upload = self.s3.generate_presigned_post(
            self.bucket, key, Fields=fields,
            Conditions=[["content-length-range", 1, MAX_PHOTO_BYTES], fields],
            ExpiresIn=180,
        )
        return {"object_key":key, **upload}

    def validate_evidence(self, assignment_id, actor, object_key):
        self.evidence_assignment(assignment_id, actor)
        return self.validate_photo(f"evidence/{assignment_id}/", object_key)

    def validate_photo(self, prefix, object_key):
        from botocore.exceptions import ClientError
        from re import fullmatch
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
        for field in ("components", "score", "distance_km", "proximity_km", "volunteer_name", "notes"):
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

    def require_volunteer():
        if not actor or "coordinator" in groups:
            raise PermissionError("Sign in with a volunteer account")
        profile = workflow.get("VOLUNTEER#" + actor)
        if workflow.volunteer_state(profile) != "approved":
            raise PermissionError("Your volunteer profile needs coordinator approval")

    if method in {"GET","PUT"} and parts == ["api","volunteers","profile"]:
        if not actor or "coordinator" in groups:
            raise PermissionError("Sign in with a volunteer account")
        if method == "PUT":
            return 200, workflow.save_profile(actor, body, "volunteer" in groups)
        profile = workflow.get("VOLUNTEER#" + actor)
        return 200, {**{field:profile[field] for field in
                     ("display_name","location","contact","share_contact","availability") if field in profile},
                     "approval":workflow.volunteer_state(profile)}
    if method == "POST" and len(parts) == 4 and parts[:2] == ["api","cases"]:
        case_id, action = parts[2:]
        if action in {"contact","update","photo-upload","photo"}:
            case = workflow.reporter_access(case_id, body.get("reporter_access"))
            if action == "update":
                return 200, workflow.request_update(case)
            if action == "contact":
                return 200, workflow.reporter_contact(case)
            if case["status"] != "new" or case.get("report_photo"):
                raise Conflict("This report has closed its photo upload")
            prefix = f"reports/{case_id}/"
            if action == "photo-upload":
                return 200, workflow.presign_photo(prefix, body.get("content_type"))
            object_key = body.get("object_key")
            version = workflow.validate_photo(prefix, object_key)
            try:
                workflow.client.update_item(
                    TableName=workflow.table, Key=workflow.encode({"pk":"CASE#"+case_id}),
                    UpdateExpression="SET report_photo=:photo",
                    ConditionExpression="#state=:new AND attribute_not_exists(report_photo)",
                    ExpressionAttributeNames={"#state":"state"},
                    ExpressionAttributeValues=workflow.encode({":new":"new",":photo":{"key":object_key,"version":version}}),
                )
            except workflow.client.exceptions.ConditionalCheckFailedException as error:
                raise Conflict("This report has closed its photo upload") from error
            return 200, {"attached":True}
    if method == "GET" and len(parts) == 4 and parts[:2] == ["api","cases"] and parts[3] == "photo":
        require("coordinator")
        photo = workflow.case(parts[2]).get("report_photo")
        if not photo:
            raise Missing("Report has no photo")
        return 200, {"url":workflow.s3.generate_presigned_url(
            "get_object", Params={"Bucket":workflow.bucket,"Key":photo["key"],
                                  "ResponseContentDisposition":"attachment",
                                  **({"VersionId":photo["version"]} if photo.get("version") else {})}, ExpiresIn=180)}
    if method == "GET" and parts == ["api", "assignments"] and "coordinator" not in groups:
        require_volunteer()
        tasks = []
        for row in workflow.list("VOLUNTEER#" + actor):
            task = {name:value for name,value in row.items() if name in
                    {"id","status","expires_at","area","notes","case_id"}}
            case = workflow.get("CASE#" + row["case_id"])
            task.update({field:case[field] for field in
                         ("species","count","requested_help","observations","flags") if field in case})
            if row["status"] in {"accepted","pending_verification"}:
                task["location"] = case.get("location")
            tasks.append(task)
        return 200, tasks
    if method == "POST" and parts == ["api","uploads","presign"]:
        require_volunteer()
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
        if privileged:
            require("coordinator")
        else:
            require_volunteer()
        object_key = body.get("object_key") if action == "complete" else None
        version = workflow.validate_evidence(key, actor, object_key) if object_key is not None else None
        status = change(workflow.client, workflow.table, key, actor, action,
                        coordinator=privileged, notes=body.get("notes"), object_key=object_key, object_version=version)
        return 200, {"id":key,"status":status}

    require("coordinator")
    if method == "GET" and parts == ["api","volunteers"]:
        return 200, [{**{field:row[field] for field in
                         ("id","display_name","contact","availability","tasks") if field in row},
                      "approval":workflow.volunteer_state(row)}
                     for row in workflow.list("VOLUNTEERS")]
    if method == "PATCH" and len(parts) == 4 and parts[:2] == ["api","volunteers"] and parts[3] == "review":
        return 200, workflow.review_volunteer(parts[2], body.get("approval"), actor)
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
            return 200, [{k:v for k,v in row.items() if k not in {"pk","scope","sort","location","state","reporter_access_hash"}}
                         for row in cases]
        if parts[-1] == "assignments":
            return 200, [workflow.get("ASSIGNMENT#"+row["offer_id"]) for row in cases if row.get("offer_id")]
        return 200, {state:sum(row["status"] == state for row in cases) for state in
                     ("new","approved","offered","accepted","pending_verification","completed")}
    raise Missing("Route not found")


def email_login(body, identity, client_id, pool_id):
    from botocore.exceptions import ClientError
    from services.api.models import EmailLogin

    rejected = (401, {"detail":"Email or password is incorrect, or the email is not confirmed. You can also sign in with your username."})
    try:
        data = EmailLogin.model_validate_json(body)
    except ValueError:
        return rejected

    try:
        pages = identity.get_paginator("list_users").paginate(
            UserPoolId=pool_id, Filter="email = " + json.dumps(data.email),
        )
        matches = []
        for page in pages:
            for user in page["Users"]:
                attrs = {attr["Name"]:attr["Value"] for attr in user.get("Attributes", [])}
                if user.get("Enabled") and user.get("UserStatus") == "CONFIRMED" and attrs.get("email_verified") == "true":
                    matches.append(user["Username"])
                    if len(matches) > 1:
                        return rejected
        if not matches:
            return rejected

        response = identity.admin_initiate_auth(
            UserPoolId=pool_id, ClientId=client_id, AuthFlow="ADMIN_USER_PASSWORD_AUTH",
            AuthParameters={"USERNAME":matches[0], "PASSWORD":data.password},
        )
        token = response.get("AuthenticationResult", {}).get("IdToken")
        if token:
            return 200, {"id_token":token}
        return 409, {"detail":"This account requires an additional sign-in step. Continue with your username in Cognito."}
    except ClientError as error:
        reason = error.response["Error"]["Code"]
        if reason in {"TooManyRequestsException", "LimitExceededException"}:
            return 429, {"detail":"Too many attempts. Try again later or continue with your username."}
        if reason in {"NotAuthorizedException", "UserNotFoundException", "UserNotConfirmedException"}:
            return rejected
        if reason == "PasswordResetRequiredException":
            return 409, {"detail":"Reset your password from the Cognito username sign-in screen."}
        return 503, {"detail":"Email sign-in is unavailable. Try signing in with your username."}


def account_request(path, body, identity, client_id):
    from botocore.exceptions import ClientError
    from services.api.models import ConfirmSignup, Signup

    try:
        if path.endswith("/signup"):
            data = Signup.model_validate_json(body)
            result = identity.sign_up(
                ClientId=client_id, Username=data.username, Password=data.password,
                UserAttributes=[{"Name":"email","Value":data.email}],
            )
            return 201, {"confirmed":result.get("UserConfirmed", False)}
        data = ConfirmSignup.model_validate_json(body)
        identity.confirm_sign_up(ClientId=client_id, Username=data.username,
                                 ConfirmationCode=data.code)
        return 200, {"confirmed":True}
    except ValueError:
        return 422, {"detail":"Check your account details and try again."}
    except ClientError as error:
        reason = error.response["Error"]["Code"]
        failures = {
            "UsernameExistsException":(409,"That username is unavailable."),
            "InvalidPasswordException":(422,"Use at least eight characters, including uppercase, lowercase, a number and a symbol."),
            "CodeMismatchException":(422,"The confirmation code is incorrect."),
            "ExpiredCodeException":(422,"The confirmation code expired."),
            "TooManyRequestsException":(429,"Too many attempts. Please try again later."),
            "LimitExceededException":(429,"Too many attempts. Please try again later."),
            "CodeDeliveryFailureException":(502,"Cognito could not send the confirmation email."),
        }
        code, detail = failures.get(reason,(400,"Cognito could not complete this account request."))
        return code, {"detail":detail}


def handler(event, context):
    import boto3
    from botocore.config import Config

    method = event["requestContext"]["http"]["method"]
    path = event["rawPath"]
    if method == "GET" and path == "/api/health":
        return {"statusCode":200,"headers":{"content-type":"application/json"},
                "body":json.dumps({"status":"ok","mode":"aws"})}
    if method == "POST" and path in {"/api/accounts/signup","/api/accounts/confirm","/api/accounts/login"}:
        payload = event.get("body") or "{}"
        identity = boto3.client("cognito-idp")
        client_id = os.environ["COGNITO_CLIENT_ID"]
        code, result = (email_login(payload, identity, client_id, os.environ["COGNITO_POOL_ID"])
                        if path.endswith("/login") else account_request(path, payload, identity, client_id))
        return {"statusCode":code,"headers":{"content-type":"application/json","cache-control":"no-store"},
                "body":json.dumps(result)}
    if method == "POST" and path == "/api/location/area":
        from botocore.exceptions import BotoCoreError, ClientError
        from services.api.models import Coordinates
        try:
            coords = Coordinates.model_validate_json(event.get("body") or "{}")
        except ValueError:
            return {"statusCode":422,"body":json.dumps({"detail":"Enter valid coordinates"})}
        try:
            result = boto3.client("geo-places").reverse_geocode(
                QueryPosition=[coords.longitude,coords.latitude], MaxResults=1, IntendedUse="Storage",
            )
        except (BotoCoreError, ClientError):
            return {"statusCode":502,"body":json.dumps({"detail":"Area lookup unavailable. Enter your area manually."})}
        address = next(iter(result.get("ResultItems", [])), {}).get("Address", {})
        parts = [address.get("SubDistrict"), address.get("Locality"), address.get("District")]
        area = ", ".join(dict.fromkeys(part for part in parts if part))[:100]
        return {"statusCode":200,"headers":{"content-type":"application/json","cache-control":"no-store"},
                "body":json.dumps({"area":area})}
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
