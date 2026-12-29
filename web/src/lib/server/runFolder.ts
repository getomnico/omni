/** The folder a run works in, as omni-ai's stream endpoint takes it. */
export interface RunFolder {
    deviceId: string
    rootId: string
}

export type RunFolderOutcome = { ok: true; folder: RunFolder | null } | { ok: false; error: string }

/**
 * The folder the desktop app asked a chat's run to work in, from the stream request's query.
 * Only the app itself can name its folders: the session must be the one the device opened.
 * omni-ai then checks that the device announces the folder when the run starts.
 */
export function runFolderFromQuery(
    query: URLSearchParams,
    sessionDeviceId: string | null,
): RunFolderOutcome {
    const deviceId = query.get('deviceId')
    const rootId = query.get('rootId')
    if (deviceId === null && rootId === null) return { ok: true, folder: null }
    if (!deviceId || !rootId) {
        return { ok: false, error: 'deviceId and rootId go together' }
    }
    if (sessionDeviceId !== deviceId) {
        return { ok: false, error: 'Only the desktop app on that device can work in its folders' }
    }
    return { ok: true, folder: { deviceId, rootId } }
}
