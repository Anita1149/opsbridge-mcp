# Runbook: payments

Card authorization and settlement API.

## Symptoms
- Decline rate above 3% for 5 minutes.
- `check_service_health` reports `down` or `degraded`.

## First checks
1. Run `check_service_health` with `service_id: payments`.
2. Check the issuer gateway status page for regional outages.
3. Compare the authorization p95 latency to the previous 24 hours.

## Mitigation
- If one issuer is timing out, enable issuer failover in the payments console.
- If the service is `down` after a deploy, request a rollback with a `deployment-request`
  (validate it with `validate_payload` first).

## Escalation
Page the payments on-call after 15 minutes at sev2 or higher.
