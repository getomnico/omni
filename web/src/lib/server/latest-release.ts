import { z } from 'zod'
import { compareReleaseVersions, parseReleaseVersion, type ReleaseVersion } from './release-version'

const RELEASES_URL = 'https://api.github.com/repos/getomnico/omni/releases?per_page=100'
const CHECK_INTERVAL_MS = 12 * 60 * 60 * 1000
const RETRY_INTERVAL_MS = 60 * 60 * 1000
const REQUEST_TIMEOUT_MS = 5000

const releasesSchema = z.array(
    z.object({
        tag_name: z.string(),
        html_url: z.url(),
        draft: z.boolean(),
        prerelease: z.boolean(),
    }),
)

export interface LatestRelease {
    version: ReleaseVersion
    releaseNotesUrl: string
}

/** The highest published server release. Desktop releases have `desktop-v*` tags. */
async function fetchLatestRelease(): Promise<LatestRelease | null> {
    // Nothing about this install goes with the request. GitHub requires a User-Agent.
    const response = await fetch(RELEASES_URL, {
        headers: { Accept: 'application/vnd.github+json', 'User-Agent': 'omni' },
        signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
    })
    if (!response.ok) throw new Error(`GitHub answered ${response.status}`)

    let latest: LatestRelease | null = null
    for (const release of releasesSchema.parse(await response.json())) {
        if (release.draft || release.prerelease) continue
        const version = parseReleaseVersion(release.tag_name)
        if (!version) continue
        if (!latest || compareReleaseVersions(version, latest.version) > 0) {
            latest = { version, releaseNotesUrl: release.html_url }
        }
    }
    return latest
}

let cached: LatestRelease | null = null
let nextCheckAt = 0
let pending: Promise<LatestRelease | null> | null = null

/**
 * The latest release, asked of GitHub at most twice a day. A failed check, such as on a server
 * without internet access, keeps the last answer and is retried an hour later.
 */
export function latestRelease(onError: (error: Error) => void): Promise<LatestRelease | null> {
    if (pending) return pending
    if (Date.now() < nextCheckAt) return Promise.resolve(cached)

    pending = fetchLatestRelease()
        .then((release) => {
            cached = release
            nextCheckAt = Date.now() + CHECK_INTERVAL_MS
            return cached
        })
        .catch((error: Error) => {
            onError(error)
            nextCheckAt = Date.now() + RETRY_INTERVAL_MS
            return cached
        })
        .finally(() => {
            pending = null
        })
    return pending
}
