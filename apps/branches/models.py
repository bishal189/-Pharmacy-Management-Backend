from django.core.validators import RegexValidator
from django.db import models
from django.db.models import Q


class Branch(models.Model):
    code = models.CharField(
        max_length=20,
        unique=True,
        validators=[
            RegexValidator(
                r"\A[A-Z0-9-]+\Z", "Use uppercase letters, digits, and hyphens only."
            )
        ],
    )
    name = models.CharField(max_length=150)
    address = models.CharField(max_length=255, blank=True)
    phone = models.CharField(
        max_length=20,
        blank=True,
        validators=[RegexValidator(r"\A\+?[0-9 ()-]{6,19}\Z", "Enter a valid phone number.")],
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["code"]
        verbose_name_plural = "branches"
        constraints = [
            models.CheckConstraint(
                condition=Q(code__regex=r"^[A-Z0-9-]+$"), name="branch_code_format"
            ),
            models.CheckConstraint(condition=~Q(name=""), name="branch_name_not_empty"),
        ]

    def __str__(self):
        return f"{self.code} - {self.name}"
