# Runbook: inventory

Stock levels and reservations for the storefront.

## Symptoms
- Reservations failing or timing out at checkout.
- `check_service_health` reports `degraded` (usually replica lag).

## First checks
1. Run `check_service_health` with `service_id: inventory`.
2. Check read-replica lag on the inventory database dashboard.
3. Look for a stuck nightly reconciliation job.

## Mitigation
- Replica lag above 30s: pin reads to the primary via the feature flag `inventory-read-primary`.
- Stuck reconciliation: cancel the job; it reruns on the next schedule.

## Escalation
Page the commerce platform on-call if checkout errors exceed 1% for 10 minutes.
