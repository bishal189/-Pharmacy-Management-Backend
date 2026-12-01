import secrets
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.billing.services import create_sale
from apps.branches.models import Branch
from apps.inventory.services import adjust_stock, stock_in
from apps.medicines.models import Category, Medicine

BRANCHES = [("KTM", "Kathmandu"), ("PKR", "Pokhara")]
MEDICINES = [
    # name, category, price, cost
    ("Paracetamol 500mg", "Painkillers", "2.50", "1.50"),
    ("Ibuprofen 400mg", "Painkillers", "5.75", "3.20"),
    ("Amoxicillin 250mg", "Antibiotics", "12.00", "8.00"),
    ("Vitamin C 500mg", "Vitamins", "3.35", "2.00"),
]


class Command(BaseCommand):
    help = "Fill a development database with demo branches, users, stock, and sales."

    def add_arguments(self, parser):
        parser.add_argument(
            "--password", help="Password for every demo user. Random if omitted."
        )

    @transaction.atomic
    def handle(self, *args, password=None, **options):
        if not settings.DEBUG:
            raise CommandError("Refusing to create demo users while DJANGO_DEBUG is off.")
        codes = [code for code, _ in BRANCHES]
        if Branch.objects.filter(code__in=codes).exists():
            raise CommandError("Demo data already exists; nothing was changed.")
        names = ["demo_admin", *(f"{c.lower()}_{r}" for c in codes for r in ("admin", "staff"))]
        taken = User.objects.filter(username__in=names).values_list("username", flat=True)
        if taken:
            raise CommandError(f"Users already exist: {', '.join(sorted(taken))}.")
        if password is None:
            password = secrets.token_urlsafe(12)
        try:
            validate_password(password)
        except ValidationError as exc:
            raise CommandError(" ".join(exc.messages)) from exc

        User.objects.create_superuser("demo_admin", password=password)
        medicines = self.create_medicines()
        for code, name in BRANCHES:
            branch = Branch.objects.create(code=code, name=name)
            admin, staff = (
                User.objects.create_user(
                    f"{code.lower()}_{suffix}", password=password, role=role, branch=branch
                )
                for suffix, role in (("admin", Role.BRANCH_ADMIN), ("staff", Role.STAFF))
            )
            self.stock_branch(branch, admin, medicines)
            self.sell(branch, staff, medicines)

        self.stdout.write(self.style.SUCCESS("Demo data created."))
        self.stdout.write(f"Users: {', '.join(names)}\nPassword: {password}")

    def create_medicines(self):
        medicines = []
        for name, category_name, price, cost in MEDICINES:
            category = Category.objects.filter(name__iexact=category_name).first()
            category = category or Category.objects.create(name=category_name)
            medicine = Medicine.objects.filter(name__iexact=name).first()
            if medicine is None:
                medicine = Medicine.objects.create(
                    name=name, category=category, price=Decimal(price)
                )
            elif not medicine.is_active:
                raise CommandError(f"{name} exists but is inactive.")
            medicines.append((medicine, Decimal(cost)))
        return medicines

    def stock_branch(self, branch, user, medicines):
        today = timezone.localdate()
        for number, (medicine, cost) in enumerate(medicines, start=1):
            # One batch expiring soon and one later, to show earliest-expiry selling.
            for label, quantity, days in (("A", 12, 20), ("B", 100, 400)):
                if label == "B" and number == len(medicines):
                    continue  # leaves the last medicine low on stock
                movement, _ = stock_in(
                    user=user,
                    branch=branch,
                    medicine=medicine,
                    batch_number=f"{branch.code}-{number}{label}",
                    expiry_date=today + timedelta(days=days),
                    cost_price=cost,
                    quantity=quantity,
                    reason="Opening stock",
                    key=f"demo-stock-{number}{label}",
                )
        adjust_stock(
            user=user, batch=movement.batch, change=-2, reason="Damaged", key="demo-adjust"
        )

    def sell(self, branch, user, medicines):
        for number, quantities in enumerate(([15, 2, 1, 3], [4, 0, 2, 1]), start=1):
            create_sale(
                user=user,
                branch=branch,
                items=[
                    {"medicine": medicine.pk, "quantity": quantity}
                    for (medicine, _), quantity in zip(medicines, quantities, strict=True)
                    if quantity
                ],
                discount=Decimal("0.00"),
                customer_name="Demo customer",
                customer_phone="",
                key=f"demo-sale-{number}",
            )
