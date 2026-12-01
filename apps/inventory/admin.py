from django.contrib import admin

from apps.common.admin import ViewOnlyAdmin

from .models import Batch, StockMovement


@admin.register(Batch)
class BatchAdmin(ViewOnlyAdmin):
    list_display = ("medicine", "branch", "batch_number", "quantity", "expiry_date")
    list_select_related = ("medicine", "branch")


@admin.register(StockMovement)
class StockMovementAdmin(ViewOnlyAdmin):
    list_display = ("batch", "type", "change", "balance_after", "user", "created_at")
    list_select_related = ("batch__medicine", "user")
    list_filter = ("type",)
