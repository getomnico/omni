const BROWSERS: [RegExp, string][] = [
    [/Edg(e|A|iOS)?\//, 'Edge'],
    [/OPR\/|Opera/, 'Opera'],
    [/Firefox\/|FxiOS\//, 'Firefox'],
    [/Chrome\/|CriOS\//, 'Chrome'],
    [/Safari\//, 'Safari'],
]

const SYSTEMS: [RegExp, string][] = [
    [/iPhone|iPad|iPod/, 'iOS'],
    [/Android/, 'Android'],
    [/CrOS/, 'ChromeOS'],
    [/Mac OS X|Macintosh/, 'macOS'],
    [/Windows/, 'Windows'],
    [/Linux/, 'Linux'],
]

function firstMatch(userAgent: string, patterns: [RegExp, string][]): string | null {
    return patterns.find(([pattern]) => pattern.test(userAgent))?.[1] ?? null
}

/** A short label such as "Chrome on macOS", for lists of sessions and passkeys. */
export function describeUserAgent(userAgent: string | null): string {
    if (!userAgent) return 'Unknown device'
    const browser = firstMatch(userAgent, BROWSERS)
    const system = firstMatch(userAgent, SYSTEMS)
    if (browser && system) return `${browser} on ${system}`
    return browser ?? system ?? 'Unknown device'
}
