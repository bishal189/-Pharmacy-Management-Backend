import django_filters

from .models import Invoice


class InvoiceFilter(django_filters.FilterSet):
    # Plain IDs: a choice field would reveal which records exist in other branches.
    branch = django_filters.NumberFilter(field_name="branch_id")
    cashier = django_filters.NumberFilter(field_name="cashier_id")
    date_from = django_filters.DateFilter(field_name="created_at", lookup_expr="date__gte")
    date_to = django_filters.DateFilter(field_name="created_at", lookup_expr="date__lte")

    class Meta:
        model = Invoice
        fields = []
