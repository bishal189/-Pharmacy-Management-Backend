import threading

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.models import ProtectedError
from types import SimpleNamespace

from apps.accounts.models import Role, User
from apps.branches.models import Branch
from apps.branches.scoping import BranchScopedMixin
from tests.conftest import PASSWORD

URL = "/api/v1/branches/"
USERS = "/api/v1/users/"


def branch_url(branch):
    return f"{URL}{branch.pk}/"


def user_url(user):
    return f"{USERS}{user.pk}/"


def ids(response):
    assert response.status_code == 200
    return {row["id"] for row in response.data["results"]}


@pytest.fixture
def root(client_for, super_admin):
    return client_for(super_admin)


@pytest.fixture
def manager(client_for, branch_admin):
    return client_for(branch_admin)


@pytest.fixture
def outsider(make_user, other_branch):
    return make_user("outsider", branch=other_branch)


# --- Branch API ---


def test_super_admin_manages_all_branches(root, branch, other_branch):
    assert ids(root.get(URL)) == {branch.pk, other_branch.pk}
    created = root.post(URL, {"code": "n-1", "name": "North", "phone": "+977 1-4412345"})
    assert created.status_code == 201
    assert created.data["code"] == "N-1"
    assert root.patch(branch_url(other_branch), {"name": "New"}).status_code == 200
    assert root.delete(branch_url(other_branch)).status_code == 204
    other_branch.refresh_from_db()
    assert other_branch.name == "New" and not other_branch.is_active


@pytest.mark.parametrize(
    "overrides,field",
    [
        ({"code": "dt"}, "code"),
        ({"code": "a b"}, "code"),
        ({"code": ""}, "code"),
        ({"name": "  "}, "name"),
        ({"phone": "call me"}, "phone"),
    ],
)
def test_branch_validation(root, branch, overrides, field):
    response = root.post(URL, {"code": "NEW", "name": "New", **overrides})
    assert response.status_code == 400
    assert field in response.data["errors"]


def test_anonymous_gets_401(api, branch):
    assert api.get(URL).status_code == 401
    assert api.get(branch_url(branch)).status_code == 401


@pytest.mark.parametrize("fixture", ["branch_admin", "staff"])
def test_others_only_view_their_own_branch(
    request, client_for, branch, other_branch, fixture
):
    client = client_for(request.getfixturevalue(fixture))
    assert ids(client.get(URL)) == {branch.pk}
    assert client.get(branch_url(branch)).status_code == 200
    assert client.get(branch_url(other_branch)).status_code == 404
    for target in (branch, other_branch):
        assert client.patch(branch_url(target), {"name": "X"}).status_code == 403
        assert client.delete(branch_url(target)).status_code == 403
    assert client.post(URL, {"code": "X", "name": "X"}).status_code == 403


# --- Branch Admin managing users ---


def test_branch_admin_sees_only_own_staff(manager, staff, super_admin, outsider, make_user):
    make_user("manager2", Role.BRANCH_ADMIN)
    assert ids(manager.get(USERS)) == {staff.pk}
    assert ids(manager.get(USERS, {"role": "BRANCH_ADMIN"})) == set()
    assert ids(manager.get(USERS, {"search": "outsider"})) == set()


def test_branch_filter_does_not_leak(manager, staff, outsider, other_branch):
    response = manager.get(USERS, {"branch": other_branch.pk})
    assert ids(response) == set()


@pytest.mark.parametrize("method", ["get", "patch", "put", "delete"])
def test_cross_branch_user_access_is_404(manager, outsider, method):
    response = getattr(manager, method)(user_url(outsider), {"first_name": "Hacked"})
    assert response.status_code == 404
    outsider.refresh_from_db()
    assert outsider.is_active and outsider.first_name == ""


@pytest.mark.parametrize("send_branch", [True, False])
def test_branch_admin_creates_staff_in_own_branch(manager, branch, send_branch):
    body = {"username": "new", "password": PASSWORD}
    if send_branch:
        body["branch"] = branch.pk
    assert manager.post(USERS, body).status_code == 201
    user = User.objects.get(username="new")
    assert (user.role, user.branch_id) == (Role.STAFF, branch.pk)


@pytest.mark.parametrize("role", [Role.BRANCH_ADMIN, Role.SUPER_ADMIN])
def test_branch_admin_cannot_grant_roles(manager, staff, role):
    body = {"username": "new", "password": PASSWORD, "role": role}
    assert "role" in manager.post(USERS, body).data["errors"]
    response = manager.patch(user_url(staff), {"role": role})
    assert response.status_code == 400 and "role" in response.data["errors"]
    staff.refresh_from_db()
    assert staff.role == Role.STAFF
    assert not User.objects.filter(username="new").exists()


def test_branch_admin_cannot_use_other_branch(manager, staff, other_branch):
    body = {"username": "new", "password": PASSWORD, "branch": other_branch.pk}
    create = manager.post(USERS, body)
    move = manager.patch(user_url(staff), {"branch": other_branch.pk})
    clear = manager.patch(user_url(staff), {"branch": None}, format="json")
    missing = manager.patch(user_url(staff), {"branch": 999999})
    assert [r.status_code for r in (create, move, clear, missing)] == [400] * 4
    # A real foreign branch must be indistinguishable from a nonexistent one.
    assert move.data["errors"]["branch"][0].code == missing.data["errors"]["branch"][0].code
    staff.refresh_from_db()
    assert staff.branch_id != other_branch.pk


def test_branch_admin_edits_and_deactivates_staff(manager, staff):
    assert manager.patch(user_url(staff), {"first_name": "Sita"}).status_code == 200
    assert manager.delete(user_url(staff)).status_code == 204
    staff.refresh_from_db()
    assert staff.first_name == "Sita" and not staff.is_active


def test_staff_cannot_use_user_api(client_for, staff):
    client = client_for(staff)
    assert client.get(USERS).status_code == 403
    assert client.post(USERS, {}).status_code == 403
    assert client.patch(user_url(staff), {"first_name": "x"}).status_code == 403
    assert client.delete(user_url(staff)).status_code == 403


# --- Assigning users ---


def test_super_admin_assigns_users(root, staff, other_branch):
    assert root.patch(user_url(staff), {"branch": other_branch.pk}).status_code == 200
    staff.refresh_from_db()
    assert staff.branch_id == other_branch.pk


@pytest.mark.parametrize("role", [Role.BRANCH_ADMIN, Role.STAFF])
def test_branch_is_required_for_non_super_admins(root, role):
    response = root.post(USERS, {"username": "n", "password": PASSWORD, "role": role})
    assert response.status_code == 400 and "branch" in response.data["errors"]


def test_super_admin_role_has_no_branch(root, staff, branch):
    body = {"username": "n", "password": PASSWORD, "role": "SUPER_ADMIN", "branch": branch.pk}
    assert "branch" in root.post(USERS, body).data["errors"]
    # Promotion clears the branch; demotion needs one.
    assert root.patch(user_url(staff), {"role": "SUPER_ADMIN"}).status_code == 200
    staff.refresh_from_db()
    assert staff.branch_id is None
    assert "branch" in root.patch(user_url(staff), {"role": "STAFF"}).data["errors"]


def test_cannot_assign_to_inactive_branch(root, staff, other_branch):
    Branch.objects.filter(pk=other_branch.pk).update(is_active=False)
    response = root.patch(user_url(staff), {"branch": other_branch.pk})
    assert response.status_code == 400 and "branch" in response.data["errors"]


def test_branch_move_applies_to_existing_token(manager, branch_admin, staff, outsider, other_branch):
    branch_admin.branch = other_branch
    branch_admin.save()
    assert ids(manager.get(USERS)) == {outsider.pk}
    assert manager.get(user_url(staff)).status_code == 404


@pytest.mark.parametrize("fixture", ["branch_admin", "staff"])
def test_inactive_branch_blocks_its_users(request, client_for, branch, fixture):
    client = client_for(request.getfixturevalue(fixture))
    branch.is_active = False
    branch.save()
    assert client.get(URL).status_code == 403
    assert client.get(USERS).status_code == 403
    # The profile stays available, so a client can explain why.
    me = client.get("/api/v1/auth/me/")
    assert me.status_code == 200 and me.data["branch"]["is_active"] is False
    branch.is_active = True
    branch.save()
    assert client.get(URL).status_code == 200


# --- Shared scoping and database rules ---


def test_scoping_fails_closed(branch, super_admin, staff):
    class Base:
        def get_queryset(self):
            return Branch.objects.all()

    class View(BranchScopedMixin, Base):
        branch_field = "id"

    def visible(user):
        view = View()
        view.request = SimpleNamespace(user=user)
        return view.get_queryset().count()

    assert visible(super_admin) == 1
    assert visible(staff) == 1
    assert visible(User(role=Role.STAFF)) == 0
    assert visible(AnonymousUser()) == 0


@pytest.mark.parametrize(
    "change", [{"branch": None}, {"role": "SUPER_ADMIN"}]
)
def test_database_enforces_branch_assignment(staff, change):
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.filter(pk=staff.pk).update(**change)


@pytest.mark.parametrize("change", [{"code": "a b"}, {"name": ""}, {"code": "UP"}])
def test_database_enforces_branch_fields(branch, other_branch, change):
    with pytest.raises(IntegrityError), transaction.atomic():
        Branch.objects.filter(pk=branch.pk).update(**change)


def test_branch_with_users_cannot_be_hard_deleted(branch, staff):
    with pytest.raises(ProtectedError):
        branch.delete()


def test_model_validation_gives_a_readable_error(branch):
    with pytest.raises(ValidationError, match="need a branch"):
        User(username="x", role=Role.STAFF).clean()
    with pytest.raises(ValidationError, match="cannot be assigned"):
        User(username="x", role=Role.SUPER_ADMIN, branch=branch).clean()


@pytest.mark.django_db(transaction=True)
def test_concurrent_move_is_not_overwritten(manager, staff, other_branch):
    """A Branch Admin edit that waits on a move must not undo the move."""
    codes = []

    def edit():
        try:
            codes.append(
                manager.patch(user_url(staff), {"first_name": "Late"}).status_code
            )
        finally:
            connection.close()

    thread = threading.Thread(target=edit)
    with transaction.atomic():
        User.objects.filter(pk=staff.pk).update(branch=other_branch)
        thread.start()
        thread.join(timeout=1.5)
        assert thread.is_alive(), "the edit should wait for the row lock"
    thread.join(timeout=20)

    staff.refresh_from_db()
    assert codes == [404]
    assert staff.branch_id == other_branch.pk and staff.first_name == ""
