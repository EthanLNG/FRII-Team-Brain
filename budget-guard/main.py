"""Budget guard for a Team Brain Google Cloud project.

Google Cloud budgets only send alerts; they never stop spending. This small function makes the
cap hard. The project's budget publishes its current spend to a Pub/Sub topic several times a day,
and when spend reaches TRIGGER_SHARE of the budget, the function unlinks the project from its
billing account. That shuts the brain down until billing is linked again by hand.

Below the trigger it does nothing except confirm that it still holds the permission it would need,
so a broken guard shows up in the logs instead of failing silently on the day it matters.
"""

import base64
import json
import os

import functions_framework
import google.auth
from google.auth.transport.requests import AuthorizedSession

PROJECT = os.environ["TARGET_PROJECT"]
TRIGGER_SHARE = float(os.environ.get("TRIGGER_SHARE", "0.9"))
BILLING_INFO = f"https://cloudbilling.googleapis.com/v1/projects/{PROJECT}/billingInfo"
TEST_PERMISSIONS = f"https://cloudresourcemanager.googleapis.com/v1/projects/{PROJECT}:testIamPermissions"
PERMISSION = "resourcemanager.projects.deleteBillingAssignment"


def log(severity: str, message: str, **fields) -> None:
    print(json.dumps({"severity": severity, "message": message, **fields}), flush=True)


def session() -> AuthorizedSession:
    credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    return AuthorizedSession(credentials)


@functions_framework.http
def guard(request):
    envelope = request.get_json(silent=True) or {}
    raw = envelope.get("message", {}).get("data", "")
    data = json.loads(base64.b64decode(raw).decode("utf-8")) if raw else {}
    cost = float(data.get("costAmount", 0) or 0)
    budget = float(data.get("budgetAmount", 0) or 0)
    currency = data.get("currencyCode", "")
    http = session()

    if budget <= 0 or cost < budget * TRIGGER_SHARE:
        granted = http.post(TEST_PERMISSIONS, json={"permissions": [PERMISSION]}).json().get("permissions", [])
        ready = PERMISSION in granted
        log(
            "INFO" if ready else "ERROR",
            "Under the cap." if ready else "Under the cap, but the guard can't turn billing off.",
            cost=cost, budget=budget, currency=currency, can_disable_billing=ready,
        )
        return {"action": "none", "cost": cost, "budget": budget, "can_disable_billing": ready}

    info = http.get(BILLING_INFO).json()
    if not info.get("billingEnabled"):
        log("WARNING", "Over the cap; billing is already off.", cost=cost, budget=budget, currency=currency)
        return {"action": "none", "reason": "billing already off"}

    response = http.put(BILLING_INFO, json={"billingAccountName": ""})
    if response.status_code != 200:
        log("ERROR", "Over the cap, but turning billing off failed.", status=response.status_code, body=response.text[:500])
        return ({"action": "failed", "status": response.status_code}, 500)
    log("CRITICAL", "Over the cap: billing turned off for the project.", cost=cost, budget=budget, currency=currency)
    return {"action": "billing disabled", "cost": cost, "budget": budget}
