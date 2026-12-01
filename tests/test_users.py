import threading

import pytest
from django.contrib.auth.models import AnonymousUser
from django.db import IntegrityError, connection, transaction

from apps.accounts.models import Role, User
from apps.branches.models import Branch
from apps.accounts.permissions import IsAnyRole, IsBranchAdminOrAbove, IsSuperAdmin
from tests.conftest import PASSWORD

URL = "/api/v1/users/"


def detail(user):
    return f"{URL}{user.pk}/"


def payload(**overrides):
    return {"username": "newbie", "password": PASSWORD, "role": "STAFF", **overrides}


@pytest.fixture
def admin_client(client_for, super_admin):
    return client_for(super_admin)


@pytest.mark.parametrize(
    "permission,allowed",
    [
        (IsSuperAdmin, {Role.SUPER_ADMIN}),
        (IsBranchAdminOrAbove, {Role.SUPER_ADMIN, Role.BRANCH_ADMIN}),
        (IsAnyRole, set(Role)),
    ],
)
def test_permission_classes(rf, permission, allowed):
    request = rf.get("/")
    for role in Role:
        request.user = User(role=role, branch=Branch(is_active=True))
        assert permission().has_permission(request, None) is (role in allowed)
    request.user = AnonymousUser()
    assert permission().has_permission(request, None) is False


@pytest.mark.parametrize("fixture", ["branch_admin", "staff"])
def test_lower_roles_cannot_escalate(request, client_for, super_admin, fixture):
    user = request.getfixturevalue(fixture)
    client = client_for(user)
    responses = [
        client.get(detail(super_admin)),
        client.patch(detail(user), {"role": "SUPER_ADMIN"}),
        client.put(detail(user), payload(role="SUPER_ADMIN")),
        client.delete(detail(super_admin)),
    ]
    # Staff have no access at all; to a Branch Admin these users do not exist.
    expected = 403 if user.role == Role.STAFF else 404
    assert [r.status_code for r in responses] == [expected] * 4
    user.refresh_from_db()
    assert user.role == Role(request.getfixturevalue(fixture).role)
    assert not user.is_super_admin


def test_anonymous_gets_401(api, db):
    assert api.get(URL).status_code == 401
    assert api.post(URL, payload()).status_code == 401


@pytest.mark.parametrize("role", list(Role))
def test_create_user(admin_client, branch, role):
    body = payload(role=role, is_superuser=True, is_staff=True)
    if role != Role.SUPER_ADMIN:
        body["branch"] = branch.pk
    response = admin_client.post(URL, body)
    assert response.status_code == 201
    assert "password" not in response.data
    user = User.objects.get(username="newbie")
    assert user.role == role
    assert user.check_password(PASSWORD)
    assert not user.is_superuser and not user.is_staff


@pytest.mark.parametrize(
    "overrides,field",
    [
        ({"username": "root"}, "username"),
        ({"username": ""}, "username"),
        ({"role": "KING"}, "role"),
        ({"email": "nope"}, "email"),
        ({"password": "12345"}, "password"),
        ({"username": "samantha.jones", "password": "samantha.jones"}, "password"),
    ],
)
def test_create_validation(admin_client, branch, overrides, field):
    response = admin_client.post(URL, payload(branch=branch.pk, **overrides))
    assert response.status_code == 400
    assert field in response.data["errors"]


def test_create_requires_password(admin_client, branch):
    response = admin_client.post(URL, {"username": "newbie", "branch": branch.pk})
    assert response.status_code == 400
    assert "password" in response.data["errors"]


def test_update_and_password_reset(admin_client, staff):
    response = admin_client.patch(
        detail(staff), {"role": "BRANCH_ADMIN", "password": "Reset-Pass-2026!"}
    )
    assert response.status_code == 200
    staff.refresh_from_db()
    assert staff.role == Role.BRANCH_ADMIN
    assert staff.check_password("Reset-Pass-2026!")


def test_patch_without_password_keeps_it(admin_client, staff):
    assert admin_client.patch(detail(staff), {"first_name": "A"}).status_code == 200
    staff.refresh_from_db()
    assert staff.check_password(PASSWORD)


def test_filter_and_search(admin_client, staff, branch_admin):
    by_role = admin_client.get(URL, {"role": "STAFF"}).data["results"]
    by_text = admin_client.get(URL, {"search": "manag"}).data["results"]
    assert [u["username"] for u in by_role] == ["cashier"]
    assert [u["username"] for u in by_text] == ["manager"]


def test_unknown_user_is_404(admin_client):
    assert admin_client.get(f"{URL}999999/").status_code == 404


def test_delete_deactivates(admin_client, staff):
    assert admin_client.delete(detail(staff)).status_code == 204
    staff.refresh_from_db()
    assert staff.is_active is False


@pytest.mark.parametrize(
    "body", [{"role": "STAFF"}, {"is_active": False}, {"password": "Other-Pass-2026!"}]
)
def test_super_admin_cannot_change_own_access(admin_client, super_admin, body):
    response = admin_client.patch(detail(super_admin), body, format="json")
    assert response.status_code == 400
    super_admin.refresh_from_db()
    assert super_admin.is_super_admin and super_admin.is_active
    assert super_admin.check_password(PASSWORD)


def test_super_admin_cannot_delete_self(admin_client, super_admin):
    assert admin_client.delete(detail(super_admin)).status_code == 400
    super_admin.refresh_from_db()
    assert super_admin.is_active


def test_role_change_applies_to_existing_token(
    client_for, super_admin, make_user, branch
):
    other = make_user("other", Role.SUPER_ADMIN)
    other_client = client_for(other)
    assert other_client.get(URL).status_code == 200
    client_for(super_admin).patch(
        detail(other), {"role": "STAFF", "branch": branch.pk}
    )
    assert other_client.get(URL).status_code == 403


def test_create_superuser_gets_role_and_demotion_removes_admin_site(branch):
    user = User.objects.create_superuser("boss", "", PASSWORD)
    assert user.is_super_admin and user.is_superuser
    user.role = Role.STAFF
    user.branch = branch
    user.save()
    user.refresh_from_db()
    assert not user.is_superuser and not user.is_staff


@pytest.mark.parametrize("change", [{"role": "KING"}, {"is_superuser": True}])
def test_database_rejects_invalid_role_state(staff, change):
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.filter(pk=staff.pk).update(**change)


@pytest.mark.django_db(transaction=True)
def test_super_admins_cannot_remove_each_other_at_once(client_for, make_user):
    a, b = (make_user(n, Role.SUPER_ADMIN) for n in ("a", "b"))
    jobs = [(client_for(a), detail(b)), (client_for(b), detail(a))]
    barrier = threading.Barrier(2)
    codes = []

    def run(client, url):
        try:
            barrier.wait(timeout=10)
            codes.append(client.delete(url).status_code)
        finally:
            connection.close()

    threads = [threading.Thread(target=run, args=job) for job in jobs]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)

    # The loser gets 403, or 401 if it authenticates after being deactivated.
    assert len(codes) == 2 and codes.count(204) == 1
    assert User.objects.filter(role=Role.SUPER_ADMIN, is_active=True).count() == 1
