import django_filters
from django.utils import timezone

from .models import Batch


class BatchFilter(django_filters.FilterSet):
    # Plain IDs: a choice field would reveal which records exist in other branches.
    branch = django_filters.NumberFilter(field_name="branch_id")
    medicine = django_filters.NumberFilter(field_name="medicine_id")
    expired = django_filters.BooleanFilter(method="filter_expired")

    class Meta:
        model = Batch
        fields = []

    def filter_expired(self, queryset, name, value):
        lookup = "expiry_date__lt" if value else "expiry_date__gte"
        return queryset.filter(**{lookup: timezone.localdate()})
