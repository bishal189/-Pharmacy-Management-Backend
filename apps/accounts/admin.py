from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin

from .models import User


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    list_display = ("username", "email", "role", "branch", "is_active")
    list_select_related = ("branch",)
    list_filter = ("role", "is_active")
    fieldsets = DjangoUserAdmin.fieldsets + (("Pharmacy", {"fields": ("role", "branch")}),)
    add_fieldsets = DjangoUserAdmin.add_fieldsets + (
        ("Pharmacy", {"fields": ("role", "branch")}),
    )
