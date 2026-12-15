from parley.auth.permissions import Role, can


def test_each_role_gets_only_its_own_capabilities():
    assert can("interviewee", "interview.take")
    assert can("interviewee", "history.view_own")
    assert not can("interviewee", "transcripts.view")
    assert can("evaluator", "transcripts.view")
    assert can("evaluator", "evaluation.write")
    assert not can("evaluator", "users.manage")
    assert not can("evaluator", "outcomes.publish")
    assert can("admin", "users.manage")
    assert can("admin", "outcomes.publish")
    assert can("admin", "audit.view")
    assert not can("admin", "interview.take")


def test_enum_values_work_too():
    assert can(Role.ADMIN, "users.manage")
    assert not can(Role.INTERVIEWEE, "users.manage")


def test_unknown_roles_and_permissions_are_denied():
    assert not can("nobody", "users.manage")
    assert not can("admin", "made.up")
