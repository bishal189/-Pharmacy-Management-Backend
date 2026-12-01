from rest_framework.exceptions import ValidationError

from .models import Branch


class BranchScopedMixin:
    """Limit a view's queryset to the branches the user may access.

    Objects in other branches are filtered out, so they return 404 and their
    existence is not revealed. Set `branch_field` to the lookup path of the branch.
    """

    branch_field = "branch_id"

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user
        if not user.is_authenticated:
            return queryset.none()
        if user.is_super_admin:
            return queryset
        if user.branch_id is None:
            return queryset.none()
        return queryset.filter(**{self.branch_field: user.branch_id})


def requested_branch_id(request):
    """Branch selected by `?branch=`, or None for all branches (Super Admins only).

    Asking for another branch fails the same way as asking for a nonexistent one.
    """
    user = request.user
    value = request.query_params.get("branch")
    if not value:
        return None if user.is_super_admin else user.branch_id
    allowed = Branch.objects.all()
    if not user.is_super_admin:
        allowed = allowed.filter(pk=user.branch_id)
    if value.isascii() and value.isdigit() and len(value) < 19:
        branch_id = allowed.filter(pk=value).values_list("pk", flat=True).first()
        if branch_id is not None:
            return branch_id
    raise ValidationError({"branch": ["Unknown branch."]})
