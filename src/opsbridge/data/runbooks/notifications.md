# Runbook: notifications

Email, SMS and push delivery fan-out.

## Symptoms
- Delivery queue depth growing for more than 10 minutes.
- Provider webhooks reporting elevated bounces or throttling.

## First checks
1. Run `check_service_health` with `service_id: notifications`.
2. Check queue depth per channel (email, SMS, push).
3. Check each provider's status page for throttling notices.

## Mitigation
- One provider throttling: shift that channel to the secondary provider.
- Queue backlog without provider issues: scale the fan-out workers.

## Escalation
Record an `incident-note` (validate it with `validate_payload`) and page messaging on-call at sev3
or higher.
