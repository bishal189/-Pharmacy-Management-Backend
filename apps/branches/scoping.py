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
