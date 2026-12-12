import { Session } from 'electron';
import { isWorkspaceUrl } from './navigation';
import { Workspace } from './workspace';

const ALLOWED = new Set(['clipboard-read', 'clipboard-sanitized-write', 'notifications']);

export function restrictPermissions(session: Session, workspace: Workspace | null): void {
    session.setPermissionRequestHandler((_contents, permission, callback, details) => {
        callback(
            workspace !== null &&
                ALLOWED.has(permission) &&
                isWorkspaceUrl(workspace, details.requestingUrl),
        );
    });
    session.setPermissionCheckHandler((_contents, permission, requestingOrigin) => {
        return workspace !== null && ALLOWED.has(permission) && requestingOrigin === workspace.origin;
    });
    session.setDevicePermissionHandler(() => false);
}
