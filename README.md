# RideMesh

Campus ride-sharing board for hostel students and staff travelling to the railway station or airport during term breaks.

## Problem

Students leaving campus for Bhubaneswar Railway Station or BBI Airport often pay for separate cabs on the same corridor or coordinate in noisy group chats without pickup confirmation, route overlap matching, or safety reporting.

## Core Features

- **Verified Campus Accounts:** Sign in via Amazon Cognito (includes a pre-seeded demo student account for evaluation).
- **Term-Break Departure Board:** Browse and filter rides grouped by date and departure window.
- **Route Corridor Matching:** Match rides that share overlapping waypoints, not only identical start and end points, using Python matching logic and Amazon Location Service.
- **Pickup Point Confirmation:** Select and confirm campus pickup points on an interactive map, with split-fare estimates (no in-app payments).
- **Trip Record and Report Option:** Create a shared trip record once matched and submit safety reports stored in DynamoDB and routed through SQS and SNS.

## Architecture

```mermaid
flowchart LR
    U[Student Browser] --> CF[CloudFront + S3 Static Web App]
    U -->|JWT Auth| COG[Amazon Cognito]
    CF -->|HTTPS + JWT| APIGW[API Gateway HTTP API]
    APIGW --> L_API[AWS Lambda Python API]
    L_API --> DDB[(Amazon DynamoDB)]
    L_API -->|Cached Route Lookup| LOC[Amazon Location Service]
    L_API --> SQS[Amazon SQS Queue]
    SQS --> L_WRK[AWS Lambda Worker]
    L_WRK --> SNS[Amazon SNS Alerts]
    L_API --> CW[CloudWatch Logs]
```

## AWS Services Used (`eu-north-1`)

- **Amazon S3 and Amazon CloudFront:** Serves the static frontend over HTTPS.
- **Amazon Cognito:** Handles campus student sign-up, sign-in, and JWT verification.
- **Amazon API Gateway (HTTP API):** Routes API calls with a Cognito JWT authorizer, throttling, and strict CORS.
- **AWS Lambda (Python 3.12):** Runs route-corridor matching, fare-split estimates, atomic seat confirmation, trip records, and safety reports.
- **Amazon DynamoDB:** Stores rides, join requests, trip records, safety reports, and cached route data.
- **Amazon Location Service:** Computes route distance, duration, and coordinates between pickup points and destinations.
- **Amazon SQS and Amazon SNS:** Processes asynchronous match alerts and safety notifications.

## Security Design

- No `.env` files, AWS access keys, or credentials are stored in this repository.
- Backend handlers derive caller identity exclusively from verified Cognito JWT claims (`sub`, `email`).
- Seat updates use DynamoDB conditional writes to prevent overbooking races.
- API Gateway enforces route throttling and restrictive CORS origins.

## Tech Stack

- **Backend:** Python 3.12, `boto3`
- **Frontend:** HTML, CSS, JavaScript, Leaflet
- **Infrastructure:** Python `boto3` deployment scripts (`infra/deploy.py`, `infra/cleanup.py`)

## Setup

1. Configure AWS CLI locally (`aws configure`) for region `eu-north-1` without storing credentials inside the repository.
2. Deployment and run steps will be added once `infra/deploy.py`, `backend/`, and `frontend/` are implemented.
