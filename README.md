# Ansible role: drift

[![CI](https://github.com/zapotocnylubos/ansible-role-drift/actions/workflows/ci.yml/badge.svg)](https://github.com/zapotocnylubos/ansible-role-drift/actions/workflows/ci.yml)

Checks every day that your servers still match your Ansible playbook, and names each one that does not, and why. It runs
the playbook in check mode, from a fresh clone of its repository, and applies nothing.

Without it, a change made by hand, a run that ended half way, or a commit nobody applied stays unseen until the next run
overwrites it or fails on it.

## What you get

- **A check on a schedule** from one machine, with nothing to install on the servers.
- **`sudo drift`** on it says what the last check found:

  ```text
  Checked 2026-01-15 05:02.
  apps: matches
  db: 1 difference
    would change: zapotocnylubos.baseline : Write the firewall's rules
  gateway: did not answer
  The whole output: sudo drift log
  ```

- **`sudo drift run`** checks now, such as after you put something right.
- **`sudo drift log`** shows the last check's whole output, with the changed lines themselves. The last 30 are kept.
- **Metrics** for an [alert](#recipes) when a server differs, could not be checked, or when no check ran.
- **Nothing passes as checked that was not:** when every server of a play fails, Ansible silently leaves out the plays
  after it. The report says so, and names the servers it did not get to.
- **Secrets stay where they are:** differences can show some, so they are only in the log, which root alone reads. The
  journal and the metrics have the names of servers and tasks.
- Its own user without privileges, in a sandbox. Ansible at exact versions with hashes, updated by Renovate. Safe to run
  again; check mode changes nothing.

## Requirements

- **A machine of its own,** Debian 13, that runs nothing else: [it holds the keys to every server](#good-to-know).
- **Servers it reaches over SSH,** as a user with sudo and no password.
- **A playbook that is quiet:** run twice, the second run with `--check` reports no change. A task that always reports one
  is a difference every day.
- `python3-apt` on the machine for check mode. Debian's cloud images have it.

## Install

```yaml
# requirements.yml
roles:
  - name: zapotocnylubos.drift
    src: git+https://github.com/zapotocnylubos/ansible-role-drift.git
    version: v1.0.0
```

## Quick start

1. Make two keys: `ssh-keygen -t ed25519 -N '' -f servers` and `ssh-keygen -t ed25519 -N '' -f deploy`. Put both private
   ones in your vault, and delete the files when done.
2. On GitHub, add `deploy.pub` to the repository's *Settings*, *Deploy keys*, without write access.
3. On every server, let `servers.pub` in, as a user with sudo and no password. With
   [`zapotocnylubos.baseline`](https://github.com/zapotocnylubos/ansible-role-baseline) that is one more of
   `baseline_admins`, whose key works from the checking machine's address only. Not named `drift`, as the user the role
   makes is:

   ```yaml
   - name: drift-check
     keys:
       - from="10.0.0.5" ssh-ed25519 AAAA...
   ```

4. Apply the role to the machine that checks:

```yaml
# host_vars/drift.yml
drift_repository: git@github.com:acme/infrastructure.git
drift_deploy_key: "{{ vault_drift_deploy_key }}"
drift_ssh_key: "{{ vault_drift_ssh_key }}"
drift_vault_password: "{{ vault_drift_vault_password }}"
drift_known_hosts:
  - github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl
drift_arguments:
  - --extra-vars=ansible_user=drift-check
```

```yaml
# playbook.yml
- name: The drift check
  hosts: drift
  become: true
  roles:
    - zapotocnylubos.drift
```

Then `sudo drift run` on it. The machine is checked like any other when it is in the playbook: it logs in to itself.
The key above is GitHub's, as its
[documentation](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints)
lists it.

## Options

| Variable               | Default                                      | What it does                                                    |
| ---------------------- | -------------------------------------------- | --------------------------------------------------------------- |
| `drift_repository`     | required                                     | The repository with the playbook, as git clones it: `git@github.com:acme/infrastructure.git`, `ssh://...` or `https://...`. |
| `drift_ssh_key`        | required                                     | The private key that logs in to the servers.                    |
| `drift_deploy_key`     | empty                                        | The private key that may read the repository. Required over SSH. |
| `drift_known_hosts`    | `[]`                                         | Host keys known beforehand, as lines of `known_hosts`. Over SSH, the repository's host must be among them. |
| `drift_vault_password` | empty                                        | Ansible Vault's password. It replaces a `vault_password_file` in `ansible.cfg`. |
| `drift_branch`         | `main`                                       | The branch the servers should match.                            |
| `drift_playbook`       | `site.yml`                                   | The playbook, by its path in the repository.                    |
| `drift_arguments`      | `[]`                                         | More options for `ansible-playbook`, as a list, such as `--limit=all:!laptop`. |
| `drift_setup`          | `ansible-galaxy install -r requirements.yml` | What the playbook needs before it runs, as a shell command in the clone. Empty runs nothing. |
| `drift_schedule`       | `*-*-* 05:00`                                | When it is checked, as a systemd `OnCalendar`.                  |
| `drift_requirements`   | the role's                                   | A file on the controller with the versions of Ansible and of the Python packages it needs; see [Recipes](#recipes). |

Its keys are in `/etc/drift`, Ansible in `/opt/drift`, the clone and the logs in `/var/lib/drift`.

## Good to know

- **It is as good as root on every server.** Check mode logs in and becomes root as a real run does; Ansible has no lesser
  way. So whoever has this machine has all of them: give it nothing else to do, let only admins in, and nothing from
  outside. It must not be a CI runner, nor a machine that people or agents work on.
- **Whoever can push to the branch** can run code on it, and so on every server, by the next check. Protect the branch as
  you would the servers.
- **It applies nothing, as far as your playbook keeps to check mode.** A task with `check_mode: false` runs in a check too;
  use it for tasks that only read.
- **What check mode skips is not compared:** a `command` or `shell` task, unless it has `creates`, `removes` or
  `check_mode: false`. A server matches as far as the playbook can tell.
- **A commit nobody applied yet** is a difference as well. Apply it, and run the check again.
- **A run of yours during the check** can show as a difference. Check again after it.
- **The report stays as it is until the next check:** after you put something right, `sudo drift run`.
- **A new server** is trusted when first met. One whose host key changes, as after it was set up anew, does not answer until
  you forget the old key, by the address the inventory has: `sudo drift forget 10.0.0.7`, or `'[10.0.0.7]:2222'` with its
  port when that is not 22. A key you gave in `drift_known_hosts` is changed there.
- **Tasks on the controller** (`delegate_to: localhost`) run on this machine, as its user without privileges and without
  sudo.
- **Nothing here needs a backup.**

## Recipes

**Alerts, with [`zapotocnylubos.monitoring`](https://github.com/zapotocnylubos/ansible-role-monitoring)** or any
Prometheus: its agent on the machine sends the metrics, and these rules go in a file of `monitoring_center_rules`:

```yaml
groups:
  - name: drift
    rules:
      - alert: ServerDiffers
        expr: drift_differences > 0
        labels: {severity: warning}
        annotations:
          summary: "{{ $labels.server }} differs from its playbook in {{ $value }} places"
          description: "See them with sudo drift on {{ $labels.host }}. Apply the playbook, or commit the change."
      - alert: ServerNotChecked
        expr: drift_server_checked == 0
        labels: {severity: warning}
        annotations:
          summary: "{{ $labels.server }} could not be compared with its playbook"
          description: "See why with sudo drift on {{ $labels.host }}."
      - alert: DriftCheckMissed
        expr: time() - drift_last_success_timestamp_seconds > 50 * 3600
        labels: {severity: warning}
        annotations:
          summary: "No check went through the whole playbook for two days"
          description: "See why with sudo drift on {{ $labels.host }}."
```

**A machine that is often off,** such as a laptop, left out:

```yaml
drift_arguments:
  - --limit=all:!laptop
```

**Another version of Ansible, or Python packages** your playbook needs. Name them in a file, lock it with
`uv pip compile --generate-hashes --python-version 3.13 drift.in -o drift.txt`, and give the role the result:

```yaml
drift_requirements: "{{ playbook_dir }}/files/drift.txt"
```

**A repository that prepares itself with a script of its own:**

```yaml
drift_setup: bin/setup
```

## What it reports

In `/var/lib/monitoring/textfile/drift.prom`, for node_exporter's textfile collector or Alloy's:

| Metric                                 | What it says                                                          |
| -------------------------------------- | --------------------------------------------------------------------- |
| `drift_differences{server}`            | Tasks that would change this server. None for one that was not checked. |
| `drift_server_checked{server}`         | 1 when the check went through its tasks; 0 when one failed, it did not answer, or the check did not get to it. |
| `drift_last_run_success`               | Whether the last check went through the whole playbook.               |
| `drift_last_run_timestamp_seconds`     | When it ended.                                                        |
| `drift_last_success_timestamp_seconds` | When one last went through the whole playbook.                        |

A check that found differences is a success. The unit `drift.service` fails only when nothing could be compared.

## Upgrading and rolling back

Raise or lower `version`, install, apply. A new version of Ansible is installed beside the old one, which is then removed.
Nothing is kept that another version could not read.

To take the role off a machine: `sudo systemctl disable --now drift.timer`, remove the files named under
[Options](#options), `/usr/local/sbin/drift`, `/etc/systemd/system/drift.*` and
`/var/lib/monitoring/textfile/drift.prom`, and the user `drift`. Take its key off the
servers and the repository too.

## Development

```sh
bin/setup                   # the pinned tools in .venv, and the collection the tests use
.venv/bin/yamllint .
.venv/bin/ansible-lint
.venv/bin/molecule test     # needs Docker
```

`files/requirements.txt` is locked from `files/requirements.in` with the command at its top.

Molecule runs a machine that checks and a server with a repository on it, with a vault and a role from another repository.
The tests cover:

- a server that matches, and one changed by hand, which is named, and left as it is;
- the difference in the log alone, and no secret in the journal or in a file others can read;
- a server that is gone, a play it stops, and a play that breaks off between servers: those it did not get to are named;
- a repository that is gone, and a host whose key changed: no success, and the last one's time kept;
- nothing the unprivileged user leaves behind runs as root;
- the timer, and a limit;
- refusals: a password in the address, a playbook outside the repository, a broken or missing key, an unknown host, a bad
  schedule, versions without hashes, a user the role did not make;
- check mode on a fresh machine and on a converged one, and idempotence.

## License

MIT
