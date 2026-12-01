from django.db.models import DateField, IntegerField, Min, OuterRef, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.inventory.models import Batch


def with_stock(queryset, branch_id=None):
    """Annotate medicines with stock figures for one branch, or for all if None."""
    batches = Batch.objects.filter(medicine=OuterRef("pk"), quantity__gt=0)
    if branch_id is not None:
        batches = batches.filter(branch_id=branch_id)
    today = timezone.localdate()

    # Subqueries rather than joins, so the totals cannot be multiplied.
    def aggregate(batch_queryset, expression, output_field):
        rows = batch_queryset.order_by().values("medicine").annotate(v=expression)
        return Subquery(rows.values("v"), output_field=output_field)

    def total(batch_queryset):
        value = aggregate(batch_queryset, Sum("quantity"), IntegerField())
        return Coalesce(value, Value(0))

    valid = batches.filter(expiry_date__gte=today)
    return queryset.annotate(
        quantity=total(valid),
        expired_quantity=total(batches.filter(expiry_date__lt=today)),
        expiry_date=aggregate(valid, Min("expiry_date"), DateField()),
    )
