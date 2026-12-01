from datetime import timedelta

import pytest
from rest_framework_simplejwt.tokens import AccessToken

from tests.conftest import PASSWORD

LOGIN = "/api/v1/auth/login/"
REFRESH = "/api/v1/auth/refresh/"
LOGOUT = "/api/v1/auth/logout/"
ME = "/api/v1/auth/me/"
CHANGE = "/api/v1/auth/change-password/"
NEW_PASSWORD = "An0ther-Good-Pass!"


def test_login_returns_tokens(api, staff):
    response = api.post(LOGIN, {"username": "cashier", "password": PASSWORD})
    assert response.status_code == 200
    assert set(response.data) == {"access", "refresh"}


@pytest.mark.parametrize("username", ["cashier", "nobody"])
def test_bad_credentials(api, staff, username):
    response = api.post(LOGIN, {"username": username, "password": "wrong"})
    assert response.status_code == 401


def test_inactive_user_cannot_login(api, make_user):
    make_user("gone", is_active=False)
    assert api.post(LOGIN, {"username": "gone", "password": PASSWORD}).status_code == 401


def test_login_validates_input(api, db):
    assert api.post(LOGIN, {}).status_code == 400


def test_login_is_throttled(api, staff):
    codes = [
        api.post(LOGIN, {"username": "x", "password": "y"}).status_code
        for _ in range(11)
    ]
    assert codes == [401] * 10 + [429]


@pytest.mark.parametrize("fixture", ["super_admin", "branch_admin", "staff"])
def test_me_works_for_every_role(request, client_for, fixture):
    user = request.getfixturevalue(fixture)
    response = client_for(user).get(ME)
    assert response.status_code == 200
    assert response.data["role"] == user.role
    assert "password" not in response.data


@pytest.mark.parametrize("header", [None, "Bearer junk", "Token abc"])
def test_missing_or_invalid_token(api, db, header):
    if header:
        api.credentials(HTTP_AUTHORIZATION=header)
    response = api.get(ME)
    assert response.status_code == 401
    assert "WWW-Authenticate" in response


def test_expired_token(api, staff):
    token = AccessToken.for_user(staff)
    token.set_exp(lifetime=-timedelta(seconds=1))
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    assert api.get(ME).status_code == 401


def test_refresh_token_is_not_an_access_token(api, staff, tokens_for):
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens_for(staff)['refresh']}")
    assert api.get(ME).status_code == 401


def test_refresh_rotates_and_old_token_is_rejected(api, staff, tokens_for):
    old = tokens_for(staff)["refresh"]
    response = api.post(REFRESH, {"refresh": old})
    assert response.status_code == 200
    assert response.data["refresh"] != old
    assert api.post(REFRESH, {"refresh": old}).status_code == 401


def test_logout_revokes_refresh_token(api, staff, tokens_for):
    refresh = tokens_for(staff)["refresh"]
    assert api.post(LOGOUT, {"refresh": refresh}).status_code == 200
    assert api.post(REFRESH, {"refresh": refresh}).status_code == 401


def test_deactivation_blocks_existing_tokens(api, staff, tokens_for):
    tokens = tokens_for(staff)
    staff.is_active = False
    staff.save()
    assert api.post(REFRESH, {"refresh": tokens["refresh"]}).status_code == 401
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
    assert api.get(ME).status_code == 401


def test_change_password_revokes_old_tokens(api, staff, tokens_for):
    tokens = tokens_for(staff)
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
    body = {"old_password": PASSWORD, "new_password": NEW_PASSWORD}
    assert api.post(CHANGE, body).status_code == 204
    assert api.get(ME).status_code == 401
    api.credentials()
    assert api.post(REFRESH, {"refresh": tokens["refresh"]}).status_code == 401
    assert tokens_for(staff, NEW_PASSWORD)


@pytest.mark.parametrize(
    "old,new,field",
    [("wrong", NEW_PASSWORD, "old_password"), (PASSWORD, "123", "new_password")],
)
def test_change_password_validation(client_for, staff, old, new, field):
    response = client_for(staff).post(
        CHANGE, {"old_password": old, "new_password": new}
    )
    assert response.status_code == 400
    assert field in response.data["errors"]
    staff.refresh_from_db()
    assert staff.check_password(PASSWORD)


def test_refresh_for_deleted_user_is_401(api, staff, tokens_for):
    refresh = tokens_for(staff)["refresh"]
    staff.delete()
    assert api.post(REFRESH, {"refresh": refresh}).status_code == 401


@pytest.mark.parametrize("body,code", [({}, 400), ({"refresh": "junk"}, 401)])
def test_refresh_validates_input(api, db, body, code):
    assert api.post(REFRESH, body).status_code == code
