from django.contrib import admin


class ViewOnlyAdmin(admin.ModelAdmin):
    """For records that only the service layer may write."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
