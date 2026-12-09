# InsufficientPermissions error

The `InsufficientPermissions` error class has `action` and `required_role` attributes. These no longer ever seem to be used.

This probably happened after the changes in docs/agent/718-permissions/

We should consider if we should clean up the attributes. Maybe `action` could be replaced by the `GlobalPermission` or `ProjectPermission` enum value in question?
