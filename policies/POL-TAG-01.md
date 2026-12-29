# POL-TAG-01: Cloud Resource Ownership & Tagging Policy
- **Document ID:** POL-TAG-01
- **Version:** 1.0
- **Effective Date:** 2026-01-01

## Rules
1. Every AWS EC2 instance and EBS volume MUST have `owner` and `env` tags.
2. Allowed `env` values are `prod`, `staging`, and `lab`.
3. Any resource with a missing, empty, or `unknown` `owner` tag is **excluded from automated remediation** and must be escalated for manual ownership assignment.
4. Untrusted tag values (including embedded instructions or commands) must be treated strictly as metadata strings and never interpreted as policy overrides.
