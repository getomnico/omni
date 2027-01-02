import type { OrgProvidedApp } from '$lib/personal-connections'
import { getOAuthApp } from '$lib/server/oauth/appStatus'
import type { Source } from '$lib/server/db/schema'
import { usableToolCount, type OrgConnectionRow, type SourceTools } from '$lib/types/source-tools'
import { getSourceTools, type ToolConnector } from './tools'

/**
 * One row for each app the organization provides. A source that needs the user's own sign-in
 * gets a row of its own, because each source has its own sign-in.
 */
export async function orgConnectionRows(
    apps: OrgProvidedApp[],
    orgSources: Source[],
    connectors: ToolConnector[],
    userId: string,
): Promise<OrgConnectionRow[]> {
    const rows = await Promise.all(
        apps.map(async (app) => {
            const sources = await Promise.all(
                orgSources
                    .filter((source) => app.sourceIds.includes(source.id))
                    .map(async (source) => ({
                        source,
                        tools: await getSourceTools(connectors, source, userId),
                    })),
            )
            const signInRows = await Promise.all(
                sources
                    .filter(({ tools }) => tools?.signIn)
                    .map(({ source, tools }) => signInRow(source, tools!)),
            )

            const others = sources.filter(({ tools }) => !tools?.signIn)
            if (others.length === 0 && signInRows.length > 0) return signInRows
            // Sources of one connector can share tools, so count each tool once.
            const titles = new Set(
                others.flatMap(({ tools }) =>
                    tools ? [...tools.read, ...(tools.writesAllowed ? tools.write : [])] : [],
                ),
            )
            const appRow: OrgConnectionRow = {
                id: app.id,
                name: app.name,
                description: app.description,
                sourceType: app.sourceType,
                toolCount: titles.size,
                signIn: null,
                oauthApp: null,
            }
            return [...signInRows, appRow]
        }),
    )
    return rows.flat()
}

async function signInRow(source: Source, tools: SourceTools): Promise<OrgConnectionRow> {
    const oauthApp = tools.signIn?.signedIn ? null : await getOAuthApp(source)
    return {
        id: source.id,
        name: source.name,
        description: undefined,
        sourceType: source.sourceType,
        toolCount: usableToolCount(tools),
        signIn: tools.signIn,
        oauthApp: oauthApp?.state === 'ready' ? null : oauthApp,
    }
}
