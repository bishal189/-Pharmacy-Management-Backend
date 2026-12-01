import django_filters

from .models import User


class UserFilter(django_filters.FilterSet):
    # A plain ID: a choice field would reveal which other branches exist.
    branch = django_filters.NumberFilter(field_name="branch_id")

    class Meta:
        model = User
        fields = ["role", "is_active"]
