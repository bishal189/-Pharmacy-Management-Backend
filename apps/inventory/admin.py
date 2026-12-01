from django.contrib import admin

from .models import Batch, StockMovement


class ViewOnlyAdmin(admin.ModelAdmin):
    """Stock must not change without a recorded movement."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Batch)
class BatchAdmin(ViewOnlyAdmin):
    list_display = ("medicine", "branch", "batch_number", "quantity", "expiry_date")
    list_select_related = ("medicine", "branch")


@admin.register(StockMovement)
class StockMovementAdmin(ViewOnlyAdmin):
    list_display = ("batch", "type", "change", "balance_after", "user", "created_at")
    list_select_related = ("batch__medicine", "user")
    list_filter = ("type",)
