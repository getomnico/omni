<script lang="ts">
    import { page } from '$app/state'
    import { SourceType } from '$lib/types'
    import type { GmailExtra, JiraAttributes, SearchResult, SlackExtra } from '$lib/types/search'
    import { getDocumentIconPath, getSourceDisplayName } from '$lib/utils/icons'
    import { SourceLogo } from '$lib/components/app'
    import { FileText } from '@lucide/svelte'
    import { createMarkdownParser, safeHref } from '$lib/markdown/marked'
    import { formatDate } from '$lib/utils/datetime'

    let { result, sourcesLookup }: { result: SearchResult; sourcesLookup: Map<string, string> } =
        $props()

    let sourceType = $derived(sourcesLookup.get(result.document.source_id))
    let extra = $derived((result.document.metadata?.extra ?? {}) as GmailExtra & SlackExtra)
    let attributes = $derived(result.document.attributes ?? {})
    let metadata = $derived(result.document.metadata)

    let icon = $derived.by(() => {
        if (!sourceType) return { iconPath: null }
        return { iconPath: getDocumentIconPath(sourceType, result.document.content_type) }
    })

    function getDisplayDate(): string {
        const metadataDate = metadata?.updated_at || metadata?.created_at
        return formatDate(metadataDate || result.document.updated_at, page.data.user?.configuration)
    }

    function truncateContent(content: string, maxLength: number = 200) {
        if (content.length <= maxLength) return content
        return content.substring(0, maxLength) + '...'
    }

    function formatUrlAsBreadcrumbs(url: string, maxLength: number = 120): string {
        if (!url || url === 'No URL available') return url

        try {
            const urlObj = new URL(url)
            const domain = urlObj.hostname
            const pathParts = urlObj.pathname.split('/').filter((part) => part && part !== '')

            if (pathParts.length === 0) {
                return domain
            }

            const breadcrumb = [domain, ...pathParts].join(' › ')

            if (breadcrumb.length <= maxLength) {
                return breadcrumb
            }

            const separator = ' › '
            const ellipsis = '…'

            const domainLength = domain.length + separator.length
            const ellipsisLength = ellipsis.length + separator.length * 2
            let budget = maxLength - domainLength

            let i = 0
            let j = pathParts.length

            for (let removeCount = 0; removeCount <= pathParts.length; removeCount++) {
                for (let start = 0; start <= pathParts.length - removeCount; start++) {
                    const end = start + removeCount

                    let totalLength = 0

                    for (let k = 0; k < start; k++) {
                        totalLength += pathParts[k].length + separator.length
                    }

                    for (let k = end; k < pathParts.length; k++) {
                        totalLength += pathParts[k].length + separator.length
                    }

                    if (removeCount > 0 && start < end) {
                        totalLength += ellipsisLength
                    }

                    if (totalLength <= budget) {
                        i = start
                        j = end
                        break
                    }
                }

                if (j !== pathParts.length || i !== 0) {
                    break
                }
            }

            if (i === 0 && j === pathParts.length) {
                return breadcrumb
            } else if (i === j) {
                return breadcrumb
            } else {
                const firstParts = pathParts.slice(0, i)
                const lastParts = pathParts.slice(j)
                const parts = [domain, ...firstParts, ellipsis, ...lastParts]
                return parts.join(separator)
            }
        } catch {
            return url
        }
    }

    // Highlights quote indexed documents, so any HTML in them is untrusted.
    const markdown = createMarkdownParser()

    function renderHighlight(text: string): string {
        return markdown.parseInline(text.replaceAll('\n', ' '), { async: false }) as string
    }

    // Per-source facts, joined into the last meta line as plain text.
    let metaLine = $derived.by(() => {
        const parts: string[] = []
        if (metadata?.author && !/^[\w-]*:?[0-9a-f]{8}-[0-9a-f]{4}-/i.test(metadata.author)) {
            parts.push(metadata.author)
        }
        if (sourceType === SourceType.GMAIL) {
            const people = (extra?.participants ?? []).filter(
                (p) => !/no-?reply/i.test(p.split('@')[0]),
            )
            if (people.length > 0) parts.push(people.slice(0, 3).join(', '))
        } else if (sourceType === SourceType.SLACK) {
            const slack = extra?.slack
            if (slack?.authors?.length) parts.push(slack.authors.slice(0, 3).join(', '))
            if (slack?.message_count) parts.push(`${slack.message_count} messages`)
        } else if (sourceType === SourceType.JIRA) {
            const jira: JiraAttributes = attributes
            const facts = [
                jira.issue_key,
                jira.issue_type,
                jira.status,
                jira.priority,
                jira.assignee,
            ]
            parts.push(...facts.filter((fact): fact is string => Boolean(fact)))
        }
        if (sourceType === SourceType.NEXTCLOUD && typeof attributes.path === 'string') {
            parts.push(attributes.path)
        }
        parts.push(`Updated ${getDisplayDate()}`)
        return parts.join(' · ')
    })

    let location = $derived.by(() => {
        const name = sourceType ? getSourceDisplayName(sourceType as SourceType) : undefined
        const path =
            sourceType === SourceType.SLACK && metadata?.path
                ? metadata.path
                : result.document.url
                  ? formatUrlAsBreadcrumbs(result.document.url, 80)
                  : undefined
        return [name, path].filter(Boolean).join(' · ')
    })

    let snippet = $derived(
        result.highlights.length > 0
            ? result.highlights.slice(0, 2).map(renderHighlight).join(' … ')
            : null,
    )
</script>

<li class="py-4">
    <div class="text-muted-foreground flex min-w-0 items-center gap-1.5 text-xs">
        {#if icon.iconPath}
            <SourceLogo src={icon.iconPath} size={4} />
        {:else}
            <FileText class="size-4 shrink-0" />
        {/if}
        <span class="truncate">{location}</span>
    </div>
    <!-- eslint-disable svelte/no-navigation-without-resolve -- external document link -->
    <a
        href={safeHref(result.document.url) ?? '#'}
        target="_blank"
        rel="noopener noreferrer"
        class="text-foreground focus-visible:ring-ring mt-1 block rounded-sm text-base font-medium outline-none hover:underline focus-visible:ring-2">
        {result.document.title}
    </a>
    <!-- eslint-enable svelte/no-navigation-without-resolve -->
    {#if snippet}
        <p class="highlight-content text-muted-foreground mt-1 line-clamp-2 text-sm">
            <!-- eslint-disable-next-line svelte/no-at-html-tags -- markdown of searcher highlights, as before -->
            {@html snippet}
        </p>
    {:else if result.content}
        <p class="text-muted-foreground mt-1 line-clamp-2 text-sm">
            {truncateContent(result.content)}
        </p>
    {/if}
    <p class="text-faint-foreground mt-1.5 truncate text-xs">{metaLine}</p>
</li>

<style>
    .highlight-content :global(strong) {
        font-weight: 500;
        color: var(--foreground);
    }
</style>
