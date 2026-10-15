import os

import pytest

from shopfiles import FILES, write

from helix.core.gitio import Git
from helix.workspace import Workspace

@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    g = Git(root)
    g.run("init", "-q", "-b", "main")
    g.run("config", "user.email", "t@example.com")
    g.run("config", "user.name", "T")
    write(root, FILES)
    g.run("add", "-A")
    g.run("commit", "-qm", "base")
    return g


@pytest.fixture
def ws(repo):
    with Workspace(repo.root) as w:
        yield w


# Whole suite: several minutes. ``PART=2/8 pytest tests/transactions`` runs the second of eight parts, and the parts
# can run side by side, because every test has its own repository.
SLOW = {"test_ablations": 78, "test_failure_after_a_rebase_is_attributed_to_the_interaction": 37,
        "test_a_recovery_that_is_killed_as_well": 30, "test_escalates_after_repeated_failed_revisions": 29,
        "test_abort_cleans_up_and_releases": 28, "test_headline": 28, "test_edits_and_a_moving_trunk_during_a_commit":
        26, "test_two_processes_race_to_commit": 24, "test_trunk_moves_between_propose_and_commit": 23,
        "test_an_edit_at_any_step_survives": 23, "test_a_commit_killed_at_any_step": 22,
        "test_a_rebase_killed_at_any_step": 21, "test_the_branch_moves_at_any_step": 20,
        "test_withdrawn_approval_releases_whoever_waited": 20, "test_9_the_peer_lands_during_the_pair_run": 19,
        "test_unconfirmed_static_break_is_not_approved": 18, "test_11_the_notice_of_an_own_failure": 18,
        "test_edited_approval_can_be_proposed_again": 17, "test_6_always_does_not_say_so_of_what_a_test_ran": 16,
        "test_6_always_clears_it_but_says_that_nothing_ran_it": 16, "test_6_pair_keeps_what_the_run_never_touched":
        16, "test_a_notice_carries_change_contract_and_step": 15, "test_rebase_with_overlapping_edits": 15,
        "test_15_repeating_a_rejected_proposal_ends_with_a_person": 14, "test_evidence_and_required_tests": 14,
        "test_an_edit_during_a_rebase_is_taken_along": 14, "test_merge_drivers_never_run": 13,
        "test_6_a_passing_suite_that_never_runs_the_change": 13, "test_additive_change_disturbs_nobody": 12,
        "test_random_operations_never_reach_an_illegal_state": 12,
        "test_4_a_file_saved_while_the_tests_of_a_commit_run": 10,
        "test_6_a_skipped_test_is_no_evidence_and_documents_need_none": 10, "test_11_one_conflict_one_notice": 10,
        "test_git_commands_at_any_step": 9}  # seconds, roughly; only the balance depends on them


def pytest_collection_modifyitems(config, items):
    if not (part := os.environ.get("PART")):
        return
    k, n = map(int, part.split("/"))
    mine = [i for i in items if "tests/transactions/" in i.nodeid]
    full, chosen = [0.0] * n, set()
    for i in sorted(mine, key=lambda i: (-SLOW.get(i.originalname, 5), i.nodeid)):
        to = full.index(min(full))
        full[to] += SLOW.get(i.originalname, 5)
        if to == k - 1:
            chosen.add(i)
    items[:] = [i for i in items if i in chosen or i not in mine]
