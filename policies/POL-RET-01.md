# POL-RET-01: Production Protection & Storage Retention Policy
- **Document ID:** POL-RET-01
- **Version:** 1.0
- **Effective Date:** 2026-01-01

## Rules
1. Resources tagged `env=prod` or `protected=true` are **strictly protected** from any automated or agent-initiated stop, resize, or termination.
2. Unattached EBS volumes (`status=available`) must be reported as **advisory findings only**. **Automatic storage deletion is strictly prohibited.**
3. Recommendations require both CPU and Memory utilization history over the evaluation window; missing memory metrics must be marked `insufficient_evidence` with no savings action proposed.
