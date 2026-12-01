from datetime import timedelta
from decimal import Decimal
from itertools import count

import pytest
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.branches.models import Branch
from apps.inventory.models import Batch
from apps.medicines.models import Category, Medicine
from tests.contract import check_contract

PASSWORD = "Str0ng-Pharma-Pass!"


@pytest.fixture(autouse=True)
def fixed_settings(settings):
    # The result must not depend on the developer's .env.
    settings.TAX_RATE_PERCENT = Decimal("0")
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]


@pytest.fixture(autouse=True)
def clear_throttle_cache():
    cache.clear()


@pytest.fixture(autouse=True)
def check_api_contract(monkeypatch):
    """Check every API response in every test against the documented contract."""
    original = APIClient.request

    def request(self, **kwargs):
        response = original(self, **kwargs)
        check_contract(kwargs["REQUEST_METHOD"], kwargs["PATH_INFO"], response)
        return response

    monkeypatch.setattr(APIClient, "request", request)


@pytest.fixture
def api():
    return APIClient()


@pytest.fixture
def branch(db):
    return Branch.objects.create(code="DT", name="Downtown")


@pytest.fixture
def other_branch(db):
    return Branch.objects.create(code="UP", name="Uptown")


@pytest.fixture
def make_user(branch):
    def make(username, role=Role.STAFF, **kwargs):
        if role != Role.SUPER_ADMIN:
            kwargs.setdefault("branch", branch)
        return User.objects.create_user(
            username=username, password=PASSWORD, role=role, **kwargs
        )

    return make


@pytest.fixture
def super_admin(make_user):
    return make_user("root", Role.SUPER_ADMIN)


@pytest.fixture
def branch_admin(make_user):
    return make_user("manager", Role.BRANCH_ADMIN)


@pytest.fixture
def staff(make_user):
    return make_user("cashier", Role.STAFF)


@pytest.fixture
def tokens_for():
    """Log in through the real endpoint."""

    def get(user, password=PASSWORD):
        response = APIClient().post(
            "/api/v1/auth/login/", {"username": user.username, "password": password}
        )
        assert response.status_code == 200, response.data
        return response.data

    return get


@pytest.fixture
def client_for(tokens_for):
    def get(user):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens_for(user)['access']}")
        return client

    return get


@pytest.fixture
def category(db):
    return Category.objects.create(name="Painkillers")


@pytest.fixture
def medicine(category):
    return Medicine.objects.create(
        name="Paracetamol 500mg", category=category, price=Decimal("2.50")
    )


@pytest.fixture
def make_batch(branch, medicine):
    numbers = count(1)

    def make(quantity=10, days=30, **kwargs):
        defaults = {
            "branch": branch,
            "medicine": medicine,
            "batch_number": f"B{next(numbers)}",
            "cost_price": Decimal("1.00"),
            "expiry_date": timezone.localdate() + timedelta(days=days),
        }
        return Batch.objects.create(quantity=quantity, **{**defaults, **kwargs})

    return make
