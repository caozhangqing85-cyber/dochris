# Synthetic storage audit fixture

All notes here are fictional. No personal notes, company material or API credentials are used.

Run `python scripts/demo_storage_audit.py` from the repository root. The script copies this fixture into a temporary workspace, invokes the real CLI and verifies the report and unchanged input tree. It needs no API key or running service.

Expected link counts: `ok=3`, `missing=2`, `ambiguous=1`, `skipped=4`. The raw audit CLI exits 1 because this fixture intentionally contains unhealthy links; the demo script exits 0 when those expected findings and unchanged inputs are verified. The exact numbered duplicate `Known_1.md` remains on disk; the audit does not apply a migration. The cross-tier `Shared.md` replica is retained.
