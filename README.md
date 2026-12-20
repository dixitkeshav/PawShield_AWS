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

In a second terminal, start the Next.js frontend:

    npm --prefix apps/web ci
    npm --prefix apps/web run dev

Open http://localhost:3000. Submit a fictional dog report in Jaipur,
approve it as coordinator, preview allocation, and issue an offer.
Switch to the volunteer view, accept the offer, and submit delivery notes.
Return to the coordinator dashboard and verify delivery. Tracking shows
the completed status and the dashboard reflects the persisted stock balance.
The workflow test exercises the HTTP API and reopens the database to check
persistence. The demo identities are intentionally selectable and the local
server is intended for loopback only.

The browser UI uses Next.js, React, TypeScript, Tailwind CSS and shadcn/ui.
Its interactive shelter artwork was built with the Hairline figure tool.
Local development uses FastAPI and demo identities.
Completion evidence currently consists of text notes.

## AWS deployment

The frontend lives in apps/web and uses AWS Amplify Hosting.
The backend lives in services and runs on Lambda behind API Gateway HTTP API. Cognito verifies the identity and groups on privileged calls.
DynamoDB stores reports, offers, volunteers, stock and audit events. Acceptance
updates the offer, reserves stock and appends its audit entry in one transaction.
A narrow query index supports case lists and volunteer work queues. S3 keeps
evidence private and provides three-minute, size-limited upload and download
links. Verified evidence refers to a specific object version. CloudWatch
retains the Lambda execution logs for seven days.

From the repo root, use Node.js 20.9 or later, AWS CLI, SAM CLI, Python, and an authenticated AWS profile:

    bash scripts/deploy_aws.sh pawshield-deploy ap-south-1

The script creates the frontend hosting stack first, then deploys the backend
using the Amplify URL for API and S3 CORS and the Cognito callback. It publishes
the Next.js static export and a public config file containing the API URL and Cognito app client
settings. There are no credentials in that file. The backend defaults to
pawshield-demo so an existing stack in this region can retain its data. Pass a
different backend stack name as the third argument only when the account and
region do not already have the Cognito hosted domain reserved by this template.
Use the Frontend URL printed at the end. The API URL serves API routes.

Create
a coordinator and a volunteer in the output Cognito user pool and assign
each account to its corresponding group. Open the app and choose a role.
Cognito handles first sign-in and temporary password changes, then redirects
to PawShield. Sign out to switch accounts. Use the volunteer's `sub` to seed the demo inventory:

```sh
python3 -m scripts.seed_aws_demo --table TABLE_OUTPUT --region ap-south-1 --volunteer-sub COGNITO_SUB
```

Open the frontend URL, create a fictional Jaipur dog case near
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
- **AWS Budgets** can send alerts before credit is exhausted. Alerts are not
  spending limits. The template uses on-demand DynamoDB, HTTP API throttling,
  and short log retention. Review storage, traffic and resources after the demo.

Reporter photos, resource administration, and user self-service onboarding are
outside the current cloud workflow. Use only fictional data for the demo.

### Accounts, location and contact

Visitors can report and track as guests or create a Cognito account with email confirmation. Managed sign-in remains on Cognito. Team
roles are assigned through Cognito groups. A volunteer can save a profile
before approval, then sign out and back in after an administrator adds
them to the volunteer group. Saving the profile as an approved volunteer
makes it eligible for matching when marked available. Coordinator access
still requires its own group.

Automatic area lookup uses Amazon Location Places when a visitor grants
browser location permission. Coordinates remain editable and private.
Only coarse address components are returned by the lookup. The existing
stock supports shelter kits and bedding; food, water and welfare requests
remain visible to coordinators and require matching inventory before an
offer can be issued.

Reporter photos are optional and stored privately. A report receipt is saved
on the submitting browser and used to attach a photo and retrieve an opted-in
volunteer contact during an active assignment. Other browsers can use the
tracking code to view status. Volunteers can review ongoing and past tasks.

These AWS features require a full SAM and frontend deployment together.
The local SQLite demo supports manual coordinates and text evidence.

### Landing page assets

The shelter image was generated with Figma AI for the PawShield landing page.
Instrument Serif is distributed under the SIL Open Font License. A copy is
included in `apps/web/public/instrument-serif-OFL.txt`.

## Workspaces and access

- Reporters submit and track without an account. The saved receipt on the
  reporting device unlocks delivery updates and any contact details the
  assigned volunteer chose to share.
- Volunteers create and confirm an account, then submit a profile for approval.
  Approved volunteers see the requests offered to them, can accept or decline
  them, and can submit delivery notes and review their history.
- Coordinators are invited through the Cognito coordinator group. Their
  dashboard shows cases, who holds an assignment, and volunteer profiles.
  Coordinators can approve or suspend volunteers without changing passwords.
  A suspended profile is excluded from matching and loses volunteer API access.
