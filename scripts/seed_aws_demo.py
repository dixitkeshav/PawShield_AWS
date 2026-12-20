"""Seed the fictional Jaipur demo resource and one enrolled volunteer."""
import argparse
from decimal import Decimal

import boto3

from services.api.aws_workflow import Workflow


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--table", required=True)
    parser.add_argument("--region", required=True)
    parser.add_argument("--volunteer-sub", required=True)
    args = parser.parse_args()
    client = boto3.client("dynamodb", region_name=args.region)
    workflow = Workflow(client, args.table)
    identifier = args.volunteer_sub
    for record in (
        {"pk":"RESOURCE#jaipur-kit", "available":8, "reserved":0},
        {"pk":"VOLUNTEER#"+identifier, "scope":"VOLUNTEERS", "sort":identifier,
         "id":identifier, "verified":True, "tasks":["kit"], "availability":1,
         "location":[Decimal("26.921"),Decimal("75.809")]},
    ):
        try:
            workflow.create(record)
        except client.exceptions.ConditionalCheckFailedException:
            continue


if __name__ == "__main__":
    main()
