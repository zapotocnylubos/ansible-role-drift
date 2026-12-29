# Changelog

## 1.0.0 (2026-12-29)

- Every day, the servers are compared with their Ansible playbook from a fresh clone of its repository, in check mode.
- `sudo drift` names each server that differs and the tasks that would change it, and those that were not checked.
- Metrics for alerts. The differences themselves, which can show secrets, are in a log for root alone.
