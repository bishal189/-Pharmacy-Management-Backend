from rest_framework.permissions import BasePermission

from .models import Role


class HasRole(BasePermission):
    """Base class: subclasses list the roles that are allowed."""

    allowed_roles = ()

    def has_permission(self, request, view):
        user = request.user
        if not (user and user.is_authenticated and user.role in self.allowed_roles):
            return False
        # Users of a deactivated branch lose access until it is reactivated.
        return user.is_super_admin or bool(user.branch and user.branch.is_active)


class IsSuperAdmin(HasRole):
    allowed_roles = (Role.SUPER_ADMIN,)


class IsBranchAdminOrAbove(HasRole):
    allowed_roles = (Role.SUPER_ADMIN, Role.BRANCH_ADMIN)


class IsAnyRole(HasRole):
    allowed_roles = tuple(Role)
