from django.contrib import admin

from .models import Batch


@admin.register(Batch)
class BatchAdmin(admin.ModelAdmin):
    """View only, so stock cannot be changed without a recorded movement."""

    list_display = ("medicine", "branch", "batch_number", "quantity", "expiry_date")
    list_select_related = ("medicine", "branch")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
