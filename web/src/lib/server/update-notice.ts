import { env } from '$env/dynamic/private'
import type { UpdateNotice } from '$lib/types/update-notice'
import { getUser, setUser } from './db/configuration'
import { USER_CONFIGURATION_KEYS } from './db/userConfigurationSchema'
import { latestRelease } from './latest-release'
import type { Logger } from './logger'
import {
    compareReleaseVersions,
    formatReleaseVersion,
    parseReleaseVersion,
    type ReleaseVersion,
} from './release-version'

async function dismissedVersion(userId: string): Promise<ReleaseVersion | null> {
    const stored = await getUser(userId, USER_CONFIGURATION_KEYS.DISMISSED_UPDATE_VERSION)
    const value = stored?.value
    return typeof value === 'string' ? parseReleaseVersion(value) : null
}

/**
 * The newer release to tell this user about. Only admins are told, and only on a server built
 * from a release: the images of a branch build have no version to compare.
 */
export async function getUpdateNotice(
    user: { id: string; role: string },
    logger: Logger,
): Promise<UpdateNotice | null> {
    if (user.role !== 'admin' || env.UPDATE_CHECK_ENABLED === 'false') return null
    const current = env.OMNI_BUILD_VERSION ? parseReleaseVersion(env.OMNI_BUILD_VERSION) : null
    if (!current) return null

    const latest = await latestRelease((error) =>
        logger.debug('Could not check for a newer Omni release', { error: error.message }),
    )
    if (!latest || compareReleaseVersions(latest.version, current) <= 0) return null

    const dismissed = await dismissedVersion(user.id)
    if (dismissed && compareReleaseVersions(latest.version, dismissed) <= 0) return null

    return {
        currentVersion: formatReleaseVersion(current),
        latestVersion: formatReleaseVersion(latest.version),
        releaseNotesUrl: latest.releaseNotesUrl,
    }
}

/** Hides the notice from this user until a release newer than `version`. */
export async function dismissUpdateNotice(userId: string, version: string): Promise<void> {
    await setUser(userId, USER_CONFIGURATION_KEYS.DISMISSED_UPDATE_VERSION, { value: version })
}
