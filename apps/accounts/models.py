from django.contrib.auth.models import AbstractUser, UserManager as DjangoUserManager
from django.db import models
from django.db.models import Q


class Role(models.TextChoices):
    SUPER_ADMIN = "SUPER_ADMIN", "Super Admin"
    BRANCH_ADMIN = "BRANCH_ADMIN", "Branch Admin"
    STAFF = "STAFF", "Staff"


class UserManager(DjangoUserManager):
    def create_superuser(self, username, email=None, password=None, **extra_fields):
        extra_fields["role"] = Role.SUPER_ADMIN
        return super().create_superuser(username, email, password, **extra_fields)


class User(AbstractUser):
    """Custom user model for the pharmacy system.

    `role` drives API access. Django's `is_staff` and `is_superuser` only affect
    the admin site, and only a Super Admin may hold them.
    """

    role = models.CharField(max_length=20, choices=Role.choices, default=Role.STAFF)

    objects = UserManager()

    class Meta(AbstractUser.Meta):
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(role__in=Role.values), name="user_role_valid"
            ),
            models.CheckConstraint(
                condition=Q(role=Role.SUPER_ADMIN)
                | Q(is_superuser=False, is_staff=False),
                name="user_admin_flags_require_super_admin",
            ),
        ]

    @property
    def is_super_admin(self):
        return self.role == Role.SUPER_ADMIN

    def save(self, *args, **kwargs):
        # A demoted Super Admin must also lose access to the admin site.
        if not self.is_super_admin:
            self.is_staff = self.is_superuser = False
        super().save(*args, **kwargs)
