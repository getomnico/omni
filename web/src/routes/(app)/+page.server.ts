import type { PageServerLoad } from './$types.js'
import { db } from '$lib/server/db/index.js'
import { sources, documents, user as userTable } from '$lib/server/db/schema.js'
import { eq, sql } from 'drizzle-orm'
import { env } from '$env/dynamic/private'
import { logger } from '$lib/server/logger.js'
import type { SuggestedQuestion, SuggestedQuestionsResponse } from '$lib/types/search.js'
import { listActiveProviders, listAllActiveModels } from '$lib/server/db/model-providers'
import { sourcesRepository } from '$lib/server/repositories/sources'
import { getEntraAuthConfig, getOktaAuthConfig } from '$lib/server/db/auth-providers'
import { chatRepository } from '$lib/server/db/chats.js'
import { loadOktaOAuthService } from '$lib/server/oauth/okta'
import { loadEntraOAuthService } from '$lib/server/oauth/entra'
import type { SetupChecklist } from '$lib/components/first-run-checklist.svelte'
import { supportsDataSync } from '$lib/types'
import { buildHomeSuggestions } from '$lib/home-suggestions'
import { fetchAIModels, isAutoAvailable, modelRouting } from '$lib/server/ai-models'

export const load: PageServerLoad = async ({ locals, fetch }) => {
    // Get connected sources count
    const connectedSources = await db.select().from(sources).where(eq(sources.isActive, true))
    const connectedSourcesCount = connectedSources.length

    // Get total indexed documents count
    const documentsBySource = await db
        .select({
            count: sql<number>`COUNT(*)::int`,
        })
        .from(documents)

    const totalDocumentsIndexed = documentsBySource.length > 0 ? documentsBySource[0].count : 0

    // Fetch recent searches if user is logged in
    let recentSearches: string[] = []
    if (locals.user?.id) {
        try {
            const recentResponse = await fetch('/api/search/recent')
            if (recentResponse.ok) {
                const data = await recentResponse.json()
                recentSearches = data.searches || []
            }
        } catch (error) {
            console.error('Failed to fetch recent searches:', error)
        }
    }

    // Fetch suggested questions
    let suggestedQuestions: SuggestedQuestion[] = []
    try {
        const suggestedResponse = await fetch(`${env.SEARCHER_URL}/suggested-questions`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({
                user_id: locals.user?.id,
            }),
        })

        if (suggestedResponse.ok) {
            const data: SuggestedQuestionsResponse = await suggestedResponse.json()

            // Randomly pick 3 out of the available questions
            const questions: SuggestedQuestion[] = []
            const taken = new Set()
            while (questions.length < 3 && questions.length < data.questions.length) {
                const index = Math.floor(Math.random() * data.questions.length)
                if (!taken.has(index)) {
                    taken.add(index)
                    questions.push(data.questions[index])
                }
            }
            suggestedQuestions = questions
        }
    } catch (error) {
        logger.error('Failed to fetch suggested questions', { error })
    }

    logger.info('Loaded app page data', {
        userId: locals.user?.id,
        connectedSources: connectedSourcesCount,
        indexedDocuments: totalDocumentsIndexed,
        recentSearchesCount: recentSearches.length,
        suggestedQuestionsCount: suggestedQuestions.length,
    })

    const [allModels, aiModels] = await Promise.all([listAllActiveModels(), fetchAIModels()])
    const models = allModels.map((m) => ({
        id: m.id,
        displayName: m.displayName,
        providerType: m.providerType,
        isDefault: m.isDefault,
        routing: modelRouting(aiModels, m.id),
    }))

    let setupChecklist: SetupChecklist | null = null
    if (locals.user?.role === 'admin') {
        const [providers, orgSources, ssoAvailable] = await Promise.all([
            listActiveProviders(),
            sourcesRepository.getOrgWide(),
            Promise.all([loadOktaOAuthService(), loadEntraOAuthService()]).then((services) =>
                services.some((service: unknown) => service !== null),
            ),
        ])
        // Community builds have no SSO, so their last step is trying Omni out.
        const finalStep: SetupChecklist['finalStep'] = ssoAvailable
            ? {
                  kind: 'sign_in',
                  done: (await Promise.all([getOktaAuthConfig(), getEntraAuthConfig()])).some(
                      (config) => config?.enabled === true,
                  ),
              }
            : {
                  kind: 'first_question',
                  done: (await chatRepository.getByUserId(locals.user.id, { limit: 1 })).length > 0,
              }
        setupChecklist = {
            modelProvider: providers.length > 0,
            connector: orgSources.some((source) => supportsDataSync(source.integrationType)),
            finalStep,
        }
    }

    const visibleSources = locals.user?.id
        ? await sourcesRepository.getVisibleActiveForUser(locals.user.id)
        : []

    const [profile] = locals.user?.id
        ? await db
              .select({ fullName: userTable.fullName })
              .from(userTable)
              .where(eq(userTable.id, locals.user.id))
        : []

    return {
        fullName: profile?.fullName ?? null,
        setupChecklist,
        user: locals.user!,
        stats: {
            connectedSources: connectedSourcesCount,
            indexedDocuments: totalDocumentsIndexed,
        },
        recentSearches,
        suggestedQuestions,
        suggestions: buildHomeSuggestions(
            visibleSources
                .toSorted((a, b) => a.createdAt.getTime() - b.createdAt.getTime())
                .map((source) => source.sourceType),
        ),
        models,
        autoAvailable: isAutoAvailable(aiModels),
    }
}
