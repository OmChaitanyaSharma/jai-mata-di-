# RideMesh

Campus ride-sharing board for hostel students and staff travelling to the railway station or airport during term breaks.

## Live Deployment (`eu-north-1`)

- **Live Web App (AWS Amplify):** https://prod.d19re4erzevl32.amplifyapp.com
- **API Endpoint (API Gateway HTTP API):** https://rgpipu36hl.execute-api.eu-north-1.amazonaws.com
- **Evaluation Sign-In:** Click **Sign In** in the header and select any **Instant Demo Student** button (`Aarav (KP-7)` or `Ananya (QC-4)`) to authenticate via Amazon Cognito without manual sign-up.

## Problem

Students leaving campus for Bhubaneswar Railway Station or BBI Airport often pay for separate cabs on the same corridor or coordinate in noisy group chats without pickup confirmation, route overlap matching, or safety reporting.

## Core Features

- **Verified Campus Accounts:** Sign in or register via Amazon Cognito (includes pre-seeded demo student accounts for evaluation).
- **Term-Break Departure Board:** Browse and filter rides grouped by date and departure window (`Early 04-08`, `Midday 08-14`, `Evening 14-19`, `Late Night 19-24`).
- **Route Corridor Matching:** Match rides that share overlapping waypoints along KIIT, Patia, Jaydev Vihar, BBSR Station, and BBI Airport using Python corridor projection and Amazon Location Service.
- **Pickup Point Confirmation:** Select and confirm campus pickup gates on an interactive Leaflet map with split-fare estimates (no in-app payments).
- **Trip Record and Safety Reporting:** Generate a verified Trip Pass with a pickup PIN after host approval, share trip details, trigger live SOS alerts, or submit safety reports stored in DynamoDB and routed through SQS and SNS.

## Architecture

```mermaid
flowchart LR
    U[Student Browser / Phone] --> AMP[AWS Amplify Hosting]
    U -->|JWT Auth| COG[Amazon Cognito]
    AMP -->|HTTPS + JWT| APIGW[API Gateway HTTP API]
    APIGW --> L_API[AWS Lambda Python API]
    L_API --> DDB[(Amazon DynamoDB)]
    L_API -->|Cached Route Lookup| LOC[Amazon Location Service]
    L_API --> SQS[Amazon SQS Queue]
    SQS --> L_WRK[AWS Lambda Worker]
    L_WRK --> SNS[Amazon SNS Alerts]
    L_WRK --> S3R[(Amazon S3 Trip Records)]
    L_API --> CW[CloudWatch Logs]
```

## AWS Services Used (`eu-north-1`)

- **AWS Amplify Hosting & Amazon S3:** Hosts the mobile-first static frontend over HTTPS and archives confirmed Trip Records in S3.
- **Amazon Cognito:** Manages campus user authentication and issues JWT tokens.
- **Amazon API Gateway (HTTP API):** Routes API calls with a Cognito JWT authorizer, rate throttling, and strict CORS.
- **AWS Lambda (Python 3.12):** Runs the API (`ridemesh-api`) and async SQS worker (`ridemesh-worker`).
- **Amazon DynamoDB:** Single-table storage (`ridemesh-data`) for rides, requests, trip records, safety reports, watchlist alerts, and cached routes.
- **Amazon Location Service:** Computes road route geometry, distance, and duration (cached in DynamoDB).
- **Amazon SQS & Amazon SNS:** Processes asynchronous departure-window matches, pickup confirmations, safety reports, and trip SOS alerts.

## Security Design

- Zero `.env` files, AWS keys, or credentials stored in the repository.
- Backend derives caller identity strictly from verified Cognito JWT claims (`sub`, `email`).
- Seat confirmations execute inside atomic DynamoDB transactions (`TransactWriteItems`) with conditional seat checks.
- Trip Records and SOS triggers enforce participant-only authorization (`403 Forbidden` for non-participants).
- Frontend renders all user-supplied text via `textContent` (no raw HTML injection).

## Tech Stack, Libraries & AI Tools

- **Backend:** Python 3.12, `boto3`
- **Frontend:** HTML5, CSS3 (mobile-first responsive), Vanilla ES6 JavaScript, Leaflet (`1.9.4`)
- **Infrastructure:** Python `boto3` scripts (`infra/deploy.py`, `infra/cleanup.py`)
- **AI Tools Used:** Antigravity coding assistant for architecture review, implementation, and security verification.

## Setup & Deployment

### Local Run & Tests

```bash
python -m unittest discover -s tests -p "test_*.py" -v
python backend/local_server.py
# Open http://127.0.0.1:8000 (or set HOST=0.0.0.0 to test from a phone on the same Wi-Fi)
```

### Deploy to AWS (`eu-north-1`)

1. Configure AWS CLI locally (`aws configure`) for region `eu-north-1`.
2. Deploy all AWS services and upload the frontend:
   ```bash
   python infra/deploy.py --alert-email your-email@example.com
   ```
   For fast updates to Lambda code, routes, and frontend:
   ```bash
   python infra/deploy.py --fast
   ```
3. Keep services live until after the night of 16 December, then delete all resources:
   ```bash
   python infra/cleanup.py
   ```
