# PawShield AI · ShelterGrid

PawShield AI is a work-in-progress winter welfare coordination app for community
street animals. ShelterGrid ranks feasible supply and volunteer pairings using
non-clinical inputs. Qualified humans make animal welfare and treatment decisions.

## Run the current tests

From this directory, run `python3 -m unittest discover -s tests -v`.
The API workflow test requires the packages declared below.

The allocator uses the volunteer-to-supply-to-case straight-line distance as
a proxy for travel, with a default 15 km limit. Unknown reliability contributes
zero. Preview is read-only. The greedy baseline accounts for remaining supply
and capacity in memory and assigns each volunteer at most once per run.

The SQLite adapter demonstrates a local transaction boundary for offer changes,
inventory balances, and audit inserts. The race test exercises two contenders
for one unit of supply on separate database connections. See the local workflow and AWS integration sections below for current coverage.

Implementation assistance: OpenAI Codex.

## Run the local workflow

Use Python 3.11 or newer with the packages declared in `requirements.txt`.
From this directory, run:

```sh
python3 -m uvicorn services.api.main:app --host 127.0.0.1 --port 8000
python3 -m unittest discover -s tests -v
```

Open http://127.0.0.1:8000. Submit a fictional dog report in Jaipur,
approve it as coordinator, preview allocation, and issue an offer.
Switch to the volunteer view, accept the offer, and submit delivery notes.
Return to the coordinator dashboard and verify delivery. Tracking shows
the completed status and the dashboard reflects the persisted stock balance.
The workflow test exercises the HTTP API and reopens the database to check
persistence. The demo identities are intentionally selectable and the local
server is intended for loopback only.

The browser UI uses dependency-free HTML and JavaScript for local testing.
Completion evidence currently consists of text notes.

## AWS deployment

The SAM template packages the browser UI and workflow API with Lambda and API
Gateway HTTP API. Cognito verifies the identity and groups on privileged calls.
DynamoDB stores reports, offers, volunteers, stock and audit events. Acceptance
updates the offer, reserves stock and appends its audit entry in one transaction.
A narrow query index supports case lists and volunteer work queues. S3 keeps
evidence private and provides three-minute, size-limited upload and download
links. Verified evidence refers to a specific object version. CloudWatch
retains the Lambda execution logs for seven days.

Use a configured AWS profile and explicit region. The makefile builds Linux
x86-64 wheels for the Lambda Python runtime.

```sh
sam validate --template-file infrastructure/template.yaml --lint --region ap-south-1
sam build --template-file infrastructure/template.yaml
sam deploy --guided --region ap-south-1 --capabilities CAPABILITY_IAM
```

The API-hosted UI is the initial cloud interface. On the first deployment,
set `AllowedOrigin` to `http://localhost:8000`. Once CloudFormation reports
the `ApiUrl` output, redeploy the same stack with
`--parameter-overrides AllowedOrigin=<ApiUrl>` so browser photo uploads from
the hosted page are permitted by the S3 CORS policy. A deployment using a
separate frontend should set the parameter to that frontend's origin. Create
a coordinator and a volunteer in the output Cognito user pool and assign
each account to its corresponding group. Open the app and choose a role.
Cognito handles first sign-in and temporary password changes, then redirects
to PawShield. Sign out to switch accounts. Use the volunteer's `sub` to seed the demo inventory:

```sh
python3 -m scripts.seed_aws_demo --table TABLE_OUTPUT --region ap-south-1 --volunteer-sub COGNITO_SUB
```

Open the output `ApiUrl`, create a fictional Jaipur dog case near
26.918, 75.805, then approve it with the coordinator account. Preview the
allocation, issue the assignment, accept it with the volunteer account,
submit notes and optionally upload a small PNG or JPEG, then verify from the
coordinator view. Check tracking, the dashboard and the CloudWatch log group.
The seed script leaves existing inventory untouched on reruns.

Run the AWS emulator test suite with the packages in
`requirements-aws-test.txt` and the same unittest discovery command as above.
The emulator covers the end-to-end lifecycle, photo metadata and presigning,
cross-account assignment denial, insufficient stock, and repeated verification.
It does not verify real Cognito, browser-to-S3 uploads, IAM, or AWS quotas.

### Follow-on AWS services

- **EventBridge Scheduler** can run a cleanup job for offer expiry and send
  reminders through SNS. The current API disallows late acceptance and permits
  a coordinator to issue a replacement after the previous offer expires.
- **Amplify Hosting** can host a production frontend with Cognito sign-in and
  preview URLs when the UI moves beyond the single-file demo.
- **AWS Budgets** can send alerts before credit is exhausted. Alerts are not
  spending limits. The template uses on-demand DynamoDB, HTTP API throttling,
  and short log retention. Review storage, traffic and resources after the demo.

Reporter photos, resource administration, and user self-service onboarding are
outside the current cloud workflow. Use only fictional data for the demo.
