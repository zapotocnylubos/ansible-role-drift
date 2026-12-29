"""Notes what differs on each server, for the command drift, in the file DRIFT_RESULT names."""

from __future__ import annotations

import json
import os

from ansible.plugins.callback import CallbackBase

DOCUMENTATION = """
name: drift_result
type: aggregate
short_description: Notes which tasks would change each server
description: Writes the names of the tasks that would change a server or failed on it, never their results.
"""


class CallbackModule(CallbackBase):
    CALLBACK_VERSION = 2.0
    CALLBACK_TYPE = "aggregate"
    CALLBACK_NAME = "drift_result"
    CALLBACK_NEEDS_ENABLED = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.uuids = []
        self.plays = []
        self.batch = set()
        self.cut = set()
        self.cut_by = {}
        self.unreachable = set()
        self.differences = {}
        self.problems = {}

    @staticmethod
    def _host(result):
        # ansible-core 2.19 gave these their public names.
        return (getattr(result, "host", None) or result._host).get_name()

    def _note(self, notes, result):
        task = getattr(result, "task", None) or result._task
        names = notes.setdefault(self._host(result), [])
        name = " ".join(str(task.get_name()).split())
        if name not in names:
            names.append(name)

    # Ansible does not say that these end the play for the other servers as well.
    def _note_cut(self, result):
        task = getattr(result, "task", None) or result._task
        if task.any_errors_fatal or task.run_once:
            self.cut_by.setdefault(self._host(result), set()).update(self.batch)

    @staticmethod
    def _changed(result):
        task = getattr(result, "task", None) or result._task
        # These change what Ansible knows of the servers, not a server, and always say changed.
        if str(task.action).rpartition(".")[2] in ("add_host", "group_by"):
            return False
        data = getattr(result, "result", None) or result._result
        return bool(data.get("changed"))

    def v2_playbook_on_start(self, playbook):
        for play in playbook.get_plays():
            self.uuids.append(play._uuid)
            self.plays.append({"name": str(play.get_name()).strip(), "begun": False, "wanted": [], "started": []})

    # Once for each batch of the play's servers, to which the inventory is limited then.
    def v2_playbook_on_play_start(self, play):
        inventory = play.get_variable_manager()._inventory
        self.batch = {host.get_name() for host in inventory.get_hosts(play.hosts)}
        entry = self.plays[self.uuids.index(play._uuid)]
        entry["begun"] = True
        # All its batches. A group made while the playbook runs is not in --list-hosts.
        whole = {host.get_name() for host in inventory.get_hosts(play.hosts, ignore_restrictions=True)}
        entry["wanted"] = sorted(whole.union(entry["wanted"]))
        entry["started"] = sorted(self.batch.union(entry["started"]))

    # Also when max_fail_percentage ends the play for all of them.
    def v2_playbook_on_no_hosts_remaining(self):
        self.cut |= self.batch

    def v2_runner_on_ok(self, result):
        if self._changed(result):
            self._note(self.differences, result)

    def v2_runner_on_failed(self, result, ignore_errors=False):
        if self._changed(result):
            self._note(self.differences, result)
        if not ignore_errors:
            self._note(self.problems, result)
            self._note_cut(result)

    # Ansible's own count leaves out those a play ignores.
    def v2_runner_on_unreachable(self, result):
        self.unreachable.add(self._host(result))
        self._note_cut(result)

    def v2_playbook_on_stats(self, stats):
        # A failure that was rescued ended nothing.
        for name, batch in self.cut_by.items():
            if name in self.unreachable or stats.summarize(name)["failures"]:
                self.cut |= batch
        servers = {}
        for name in set(stats.processed) | self.unreachable:
            failed = bool(stats.summarize(name)["failures"])
            servers[name] = {
                "differences": self.differences.get(name, []),
                "failed": failed,
                "unreachable": name in self.unreachable,
                "cut": name in self.cut,
                "problems": self.problems.get(name, []) if failed else [],
            }
        path = os.environ["DRIFT_RESULT"]
        with open(path + ".new", "w", encoding="utf-8") as file:
            json.dump({"plays": self.plays, "servers": servers}, file)
        os.replace(path + ".new", path)
