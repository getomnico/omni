export type ReleaseVersion = readonly [major: number, minor: number, patch: number]

/** Reads `v1.2.3` or `1.2.3`. Anything else, such as a branch or a pre-release, is null. */
export function parseReleaseVersion(value: string): ReleaseVersion | null {
    const match = /^v?(\d+)\.(\d+)\.(\d+)$/.exec(value)
    if (!match) return null
    return [Number(match[1]), Number(match[2]), Number(match[3])]
}

export function compareReleaseVersions(a: ReleaseVersion, b: ReleaseVersion): number {
    return a[0] - b[0] || a[1] - b[1] || a[2] - b[2]
}

export function formatReleaseVersion(version: ReleaseVersion): string {
    return version.join('.')
}
