from io import StringIO

import pytest
from django.core.management import CommandError, call_command

from apps.accounts.models import Role, User
from apps.billing.models import Invoice
from apps.branches.models import Branch
from apps.medicines.models import Medicine
from tests.conftest import PASSWORD


@pytest.fixture(autouse=True)
def debug(settings, db):
    settings.DEBUG = True


def seed(**kwargs):
    out = StringIO()
    call_command("seed_demo", stdout=out, **kwargs)
    return out.getvalue()


def test_seed_creates_consistent_working_data(tokens_for):
    seed(password=PASSWORD)
    assert Branch.objects.count() == 2 and Invoice.objects.count() == 4
    assert {u.role for u in User.objects.all()} == set(Role)
    for user in User.objects.all():
        assert tokens_for(user)
    call_command("check_integrity", stdout=StringIO())


def test_password_is_random_by_default():
    password = seed().split("Password: ")[1].strip()
    assert len(password) >= 16
    assert User.objects.get(username="ktm_staff").check_password(password)


def test_second_run_changes_nothing():
    seed()
    with pytest.raises(CommandError, match="already exists"):
        seed()
    assert Invoice.objects.count() == 4


def test_refused_outside_debug(settings):
    settings.DEBUG = False
    with pytest.raises(CommandError, match="DJANGO_DEBUG"):
        seed()
    assert not User.objects.exists()


def test_weak_password_is_refused():
    with pytest.raises(CommandError, match="too"):
        seed(password="123")
    assert not User.objects.exists()


def test_existing_user_is_never_taken_over(make_user):
    user = make_user("demo_admin")
    with pytest.raises(CommandError, match="demo_admin"):
        seed()
    user.refresh_from_db()
    assert user.role == Role.STAFF and user.check_password(PASSWORD)


def test_existing_medicines_are_reused(medicine):
    seed()
    assert Medicine.objects.filter(name__iexact=medicine.name).count() == 1


def test_failure_leaves_nothing_behind(monkeypatch):
    def fail(**kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr("apps.billing.management.commands.seed_demo.create_sale", fail)
    with pytest.raises(RuntimeError):
        seed()
    assert not User.objects.exists() and not Branch.objects.exists()
