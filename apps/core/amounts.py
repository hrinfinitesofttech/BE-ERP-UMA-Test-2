"""Project amounts (order value, costs, profit, milestone payments) are for admins and the super admin only."""
from apps.core.rbac_permissions import is_admin


def sees_project_amounts(request):
    return bool(request is not None and is_admin(getattr(request, 'user', None)))


class HideProjectAmounts:
    """Serializer mixin: others read these fields as 0 and cannot overwrite them."""
    amount_fields = ()

    def to_internal_value(self, data):
        if not sees_project_amounts(self.context.get('request')) and self.context.get('request') is not None:
            data = data.copy() if hasattr(data, 'copy') else dict(data)
            for name in self.amount_fields:
                data.pop(name, None)
        return super().to_internal_value(data)

    def to_representation(self, instance):
        rep = super().to_representation(instance)
        if not sees_project_amounts(self.context.get('request')):
            for name in self.amount_fields:
                if name in rep:
                    rep[name] = 0
        return rep
