from django.contrib import admin

from apps.common.admin import ViewOnlyAdmin

from .models import Invoice, InvoiceItem


class InvoiceItemInline(admin.TabularInline):
    model = InvoiceItem
    can_delete = False
    extra = 0

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Invoice)
class InvoiceAdmin(ViewOnlyAdmin):
    list_display = ("number", "branch", "cashier", "total", "created_at")
    list_select_related = ("branch", "cashier")
    search_fields = ("number", "customer_name")
    inlines = [InvoiceItemInline]
