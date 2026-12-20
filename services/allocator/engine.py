"""Deterministic, non-clinical allocation scoring."""
from math import asin, cos, radians, sin, sqrt

WEIGHTS = dict(suitability=.35, distance=.25, availability=.20,
               reliability=.10, capacity=.10)
URGENCY = {"exposed": 3, "wet": 2, "no_shelter": 2, "needs_human_review": 4}


def urgency(flags):
    return sum(URGENCY.get(flag, 0) for flag in set(flags))


def distance_km(a, b):
    lat1, lon1, lat2, lon2 = map(radians, (*a, *b))
    hav = sin((lat2-lat1)/2)**2 + cos(lat1)*cos(lat2)*sin((lon2-lon1)/2)**2
    return 12742 * asin(sqrt(min(1, hav)))


def preview(case, resources, volunteers, *, authorized, max_km=15):
    ranked, rejected = [], []
    for resource in resources:
        for volunteer in volunteers:
            pair = dict(resource_id=resource["id"], volunteer_id=volunteer["id"])
            reasons = []
            quantity = case["count"]
            if not authorized or case["status"] != "approved":
                reasons.append("Case must be approved by a coordinator")
            if resource["type"] != case["task"] or case["species"] not in resource["species"]:
                reasons.append("Supply does not meet case requirements")
            if min(resource["available"], resource["capacity"]) < quantity:
                reasons.append("Insufficient stock or capacity")
            if not volunteer.get("verified") or case["task"] not in volunteer.get("tasks", []):
                reasons.append("Volunteer is ineligible")
            if not 0 < volunteer.get("availability", 0) <= 1:
                reasons.append("Availability is missing or insufficient")
            points = [volunteer.get("location"), resource.get("location"), case.get("location")]
            distance = None
            if all(points):
                distance = sum(distance_km(a, b) for a, b in zip(points, points[1:]))
            if distance is None or distance > max_km:
                reasons.append("Travel distance is unknown or exceeds the limit")
            if reasons:
                rejected.append({**pair, "reasons": reasons})
                continue
            components = dict(suitability=1, distance=1-distance/max_km,
                              availability=volunteer["availability"],
                              reliability=min(1, max(0, volunteer.get("reliability") or 0)),
                              capacity=(resource["capacity"]-quantity)/resource["capacity"])
            ranked.append({**pair, "volunteer_name": volunteer.get("display_name"),
                           "proximity_km": round(distance_km(points[0], points[2]), 2),
                           "distance_km": round(distance, 2), "quantity": quantity,
                           "score": sum(WEIGHTS[k]*v for k, v in components.items()),
                           "components": components,
                           "notes": ["Unknown reliability scores zero"] if volunteer.get("reliability") is None else []})
    ranked.sort(key=lambda row: (-row["score"], row["resource_id"], row["volunteer_id"]))
    return {"ranked": ranked, "rejected": rejected}


def greedy(cases, resources, volunteers, *, max_km=15):
    stock = [row.copy() for row in resources]
    eligible = list(volunteers)
    choices = []
    for case in sorted(cases, key=lambda row: (-urgency(row["flags"]), row["id"])):
        result = preview(case, stock, eligible, authorized=True, max_km=max_km)["ranked"]
        if result:
            choice = result[0]
            choices.append({"case_id": case["id"], **choice})
            resource = next(row for row in stock if row["id"] == choice["resource_id"])
            resource["available"] -= case["count"]
            resource["capacity"] -= case["count"]
            eligible = [row for row in eligible if row["id"] != choice["volunteer_id"]]
    return choices
