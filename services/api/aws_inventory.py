"""DynamoDB assignment transitions for the SAM API.

Items use pk values ASSIGNMENT#id, RESOURCE#id, and EVENT#id#action.
"""
import os
import time
import uuid

TRANSITIONS = {
    "accept": (["offered"], "accepted"),
    "decline": (["offered"], "declined"),
    "complete": (["accepted"], "pending_verification"),
    "verify": (["pending_verification"], "completed"),
    "cancel": (["offered", "accepted", "pending_verification"], "cancelled"),
}


class Conflict(Exception):
    pass


def key(value):
    return {"pk": {"S": value}}


def number(value):
    return {"N": str(value)}


def change(client, table, offer_id, actor, action, *, coordinator=False, notes=None, object_key=None, object_version=None):
    if action not in TRANSITIONS:
        raise ValueError("Unknown action")
    privileged = action in {"verify", "cancel"}
    if privileged != coordinator:
        raise PermissionError("Actor cannot perform this action")
    event_key = key(f"EVENT#{offer_id}#{action}")
    assignment_key = key(f"ASSIGNMENT#{offer_id}")

    def read(item_key):
        return client.get_item(TableName=table, Key=item_key, ConsistentRead=True).get("Item")

    assignment = read(assignment_key)
    if not assignment or (not coordinator and assignment["volunteer_id"]["S"] != actor):
        raise PermissionError("Assignment is unavailable")
    existing = read(event_key)
    allowed, target = TRANSITIONS[action]
    if existing and existing["actor"]["S"] == actor:
        return assignment["status"]["S"]
    status = assignment["status"]["S"]
    now = int(time.time())
    if status not in allowed or (action in {"accept", "decline"} and now >= int(assignment["expires_at"]["N"])):
        raise Conflict("Assignment is closed or expired")

    values = {":old": {"S": status}, ":new": {"S": target}}
    condition = "#state = :old"
    if not coordinator:
        values[":actor"] = {"S": actor}
        condition += " AND volunteer_id = :actor"
    if action in {"accept", "decline"}:
        values[":now"] = number(now)
        condition += " AND expires_at > :now"
    update = "SET #state = :new"
    if action == "complete":
        if not isinstance(notes, str) or not 1 <= len(notes.strip()) <= 1000:
            raise ValueError("Completion notes must contain 1–1000 characters")
        values[":notes"] = {"S": notes.strip()}
        update += ", notes = :notes"
        if object_key is not None:
            values[":object_key"] = {"S": object_key}
            update += ", object_key = :object_key"
            if object_version:
                values[":object_version"] = {"S": object_version}
                update += ", object_version = :object_version"
    writes = [
        {"Update": dict(TableName=table, Key=assignment_key, UpdateExpression=update,
                        ConditionExpression=condition, ExpressionAttributeNames={"#state": "status"},
                        ExpressionAttributeValues=values)},
        {"Put": dict(TableName=table, Item={**event_key, "actor": {"S": actor},
                                           "action": {"S": action}, "occurred_at": number(now)},
                     ConditionExpression="attribute_not_exists(pk)")},
    ]
    quantity = int(assignment["quantity"]["N"])
    if quantity <= 0:
        raise Conflict("Invalid assignment quantity")
    balance = {
        "accept": ("available - :q", "reserved + :q", "available >= :q"),
        "verify": ("available", "reserved - :q", "reserved >= :q"),
    }.get(action)
    if action == "cancel" and status != "offered":
        balance = ("available + :q", "reserved - :q", "reserved >= :q")
    if balance:
        available, reserved, check = balance
        resource_update = f"SET reserved = {reserved}"
        if available != "available":
            resource_update += f", available = {available}"
        writes.append({"Update": dict(
            TableName=table, Key=key("RESOURCE#" + assignment["resource_id"]["S"]),
            UpdateExpression=resource_update, ConditionExpression=check,
            ExpressionAttributeValues={":q": number(quantity)},
        )})
    try:
        # SDK retries reuse this exact token and payload. The audit key provides durable
        # idempotency across separate HTTP submissions with independently sampled clocks.
        client.transact_write_items(TransactItems=writes, ClientRequestToken=uuid.uuid4().hex)
    except client.exceptions.TransactionCanceledException as error:
        existing = read(event_key)
        if existing and existing["actor"]["S"] == actor:
            return read(assignment_key)["status"]["S"]
        reasons = error.response.get("CancellationReasons", [])
        if any(item.get("Code") in {"ConditionalCheckFailed", "TransactionConflict"} for item in reasons):
            raise Conflict("Assignment or inventory changed concurrently") from error
        raise
    return target


def handler(event, context):
    import json
    import boto3

    if event["routeKey"] == "GET /api/health":
        return {"statusCode": 200, "body": json.dumps({"status": "ok", "mode": "aws-inventory"})}
    claims = event["requestContext"]["authorizer"]["jwt"]["claims"]
    groups = claims.get("cognito:groups", "")
    if isinstance(groups, str):
        groups = groups.strip("[]").replace('"', "").replace("'", "").replace(",", " ").split()
    params = event["pathParameters"]
    action = params["action"]
    privileged = action in {"verify", "cancel"}
    role = "coordinator" if privileged else "volunteer"
    try:
        if role not in groups:
            raise PermissionError("Actor cannot perform this action")
        payload = json.loads(event.get("body") or "{}")
        if not isinstance(payload, dict):
            raise ValueError("Expected a JSON object")
        status = change(boto3.client("dynamodb"), os.environ["TABLE_NAME"], params["id"],
                        claims["sub"], action, coordinator=privileged, notes=payload.get("notes"))
        return {"statusCode": 200, "body": json.dumps({"status": status})}
    except (Conflict, PermissionError, ValueError) as error:
        code = {Conflict: 409, PermissionError: 403}.get(type(error), 422)
        return {"statusCode": code, "body": json.dumps({"detail": str(error)})}
