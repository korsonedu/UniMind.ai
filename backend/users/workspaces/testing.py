from users.models_workspace import WorkspaceInvite


def grant_workspace_service(member):
    end = member.workspace.service_ends_on
    invite = WorkspaceInvite.objects.create(workspace=member.workspace, created_by=member.user, name='Smoke',
        expires_on=end, service_ends_on=end, max_uses=1, used_count=1, role=member.role)
    return member.enrollments.create(invite=invite, service_ends_on=end)
