/** What Omni can do in one source, and whether the current user must sign in for it. */
export interface SourceTools {
    /** The app's name, such as "ClickUp". */
    appName: string
    read: string[]
    write: string[]
    /** True while the app has not listed all of its tools yet. */
    pending: boolean
    writesAllowed: boolean
    /** Null when users do not sign in with their own accounts. */
    signIn: ToolSignIn | null
}

export interface ToolSignIn {
    signedIn: boolean
    account: string | null
    url: string
}

export function usableToolCount(tools: SourceTools): number {
    return tools.read.length + (tools.writesAllowed ? tools.write.length : 0)
}

export function toolCountText(count: number): string {
    return `${count} ${count === 1 ? 'tool' : 'tools'}`
}
