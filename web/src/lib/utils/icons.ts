import { SourceType } from '$lib/types'

// Import icons as modules for proper Vite handling
import googleIcon from '$lib/images/icons/google.svg'
import googleAdsIcon from '$lib/images/icons/google-ads.svg'
import darwinboxIcon from '$lib/images/icons/darwinbox.jpg'
import googleDriveIcon from '$lib/images/icons/google-drive.svg'
import googleDocsIcon from '$lib/images/icons/google-docs.svg'
import googleSheetsIcon from '$lib/images/icons/google-sheets.svg'
import googleSlidesIcon from '$lib/images/icons/google-slides.svg'
import gmailIcon from '$lib/images/icons/gmail.svg'
import googleChatIcon from '$lib/images/icons/google-chat.svg'
import slackIcon from '$lib/images/icons/slack.svg'
import atlassianIcon from '$lib/images/icons/atlassian.svg'
import confluenceIcon from '$lib/images/icons/confluence.svg'
import jiraIcon from '$lib/images/icons/jira.svg'
import firefliesIcon from '$lib/images/icons/fireflies.svg'
import hubspotIcon from '$lib/images/icons/hubspot.svg'
import salesforceIcon from '$lib/images/icons/salesforce.svg'
import snowflakeIcon from '$lib/images/icons/snowflake.svg'
import zendeskIcon from '$lib/images/icons/zendesk.svg'
import microsoftIcon from '$lib/images/icons/microsoft.svg'
import oneDriveIcon from '$lib/images/icons/onedrive.svg'
import outlookIcon from '$lib/images/icons/outlook.svg'
import sharePointIcon from '$lib/images/icons/sharepoint.svg'
import teamsIcon from '$lib/images/icons/teams.svg'
import clickupIcon from '$lib/images/icons/clickup.svg'
import notionIcon from '$lib/images/icons/notion.svg'
import linearIcon from '$lib/images/icons/linear.svg'
import githubIcon from '$lib/images/icons/github.svg'
import nextcloudIcon from '$lib/images/icons/nextcloud.svg'
import paperlessIcon from '$lib/images/icons/paperless.svg'
import imapIcon from '$lib/images/icons/imap.svg'
import windshiftIcon from '$lib/images/icons/windshift.png'

// Google Workspace MIME types
const GOOGLE_DOCS_MIMETYPES = [
    'application/vnd.google-apps.document',
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'application/msword',
    'text/plain',
    'text/rtf',
]

const GOOGLE_SHEETS_MIMETYPES = [
    'application/vnd.google-apps.spreadsheet',
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'application/vnd.ms-excel',
    'text/csv',
]

const GOOGLE_SLIDES_MIMETYPES = [
    'application/vnd.google-apps.presentation',
    'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    'application/vnd.ms-powerpoint',
]

const SOURCE_TYPE_ICONS: Record<string, string> = {
    [SourceType.GOOGLE_DRIVE]: googleDriveIcon,
    [SourceType.GMAIL]: gmailIcon,
    [SourceType.GOOGLE_CHAT]: googleChatIcon,
    [SourceType.SLACK]: slackIcon,
    [SourceType.CONFLUENCE]: confluenceIcon,
    [SourceType.JIRA]: jiraIcon,
    [SourceType.FIREFLIES]: firefliesIcon,
    [SourceType.HUBSPOT]: hubspotIcon,
    [SourceType.SALESFORCE]: salesforceIcon,
    [SourceType.SNOWFLAKE]: snowflakeIcon,
    [SourceType.ZENDESK]: zendeskIcon,
    [SourceType.ONE_DRIVE]: oneDriveIcon,
    [SourceType.OUTLOOK]: outlookIcon,
    [SourceType.OUTLOOK_CALENDAR]: outlookIcon,
    [SourceType.SHARE_POINT]: sharePointIcon,
    [SourceType.MS_TEAMS]: teamsIcon,
    [SourceType.LINEAR]: linearIcon,
    [SourceType.GITHUB]: githubIcon,
    [SourceType.CLICKUP]: clickupIcon,
    [SourceType.NOTION]: notionIcon,
    [SourceType.PAPERLESS_NGX]: paperlessIcon,
    [SourceType.NEXTCLOUD]: nextcloudIcon,
    [SourceType.IMAP]: imapIcon,
    [SourceType.GOOGLE_ADS]: googleAdsIcon,
    [SourceType.DARWINBOX]: darwinboxIcon,
    [SourceType.WINDSHIFT]: windshiftIcon,
}

// Get icon based on source type and content type.
// sourceType and contentType may be undefined for historical mention blocks.
export function getDocumentIconPath(
    sourceType: string | null | undefined,
    contentType: string | null | undefined,
): string | null {
    // Guard against null/undefined before includes or record indexing
    if (sourceType === SourceType.GOOGLE_DRIVE) {
        if (
            contentType &&
            (contentType === 'document' || GOOGLE_DOCS_MIMETYPES.includes(contentType))
        ) {
            return googleDocsIcon
        }
        if (
            contentType &&
            (contentType === 'spreadsheet' || GOOGLE_SHEETS_MIMETYPES.includes(contentType))
        ) {
            return googleSheetsIcon
        }
        if (
            contentType &&
            (contentType === 'presentation' || GOOGLE_SLIDES_MIMETYPES.includes(contentType))
        ) {
            return googleSlidesIcon
        }
        return googleDriveIcon
    }

    if (sourceType) {
        return SOURCE_TYPE_ICONS[sourceType] ?? null
    }
    return null
}

const INVERT_ON_DARK_SOURCES: ReadonlySet<string> = new Set([SourceType.GITHUB, SourceType.NOTION])

// These icons are drawn in black, so they disappear on a dark background.
export function shouldInvertIconOnDark(sourceType: string): boolean {
    return INVERT_ON_DARK_SOURCES.has(sourceType)
}

export function getSourceIconPath(sourceType: string): string | null {
    return SOURCE_TYPE_ICONS[sourceType] ?? null
}

// Get source type from source ID using sources lookup
export function getSourceTypeFromId(sourceId: string, sources: any[]): string | null {
    if (!sources) return null
    const source = sources.find((s) => s.id === sourceId)
    return source?.sourceType || null
}

// Parse metadata from URL hash fragment
// Expected format: url#meta=source_type,content_type
export function parseUrlMetadata(url: string): { sourceType?: string; contentType?: string } {
    try {
        const hashIndex = url.indexOf('#meta=')
        if (hashIndex === -1) return {}

        const metaString = url.substring(hashIndex + 6) // Skip '#meta='
        const parts = metaString.split(',')

        if (parts.length === 0) return {}
        if (parts.length === 1) {
            // Could be either source_type or content_type
            // If it contains '/', it's likely a content_type
            if (parts[0].includes('/')) {
                return { contentType: parts[0] }
            } else {
                return { sourceType: parts[0] }
            }
        }

        return {
            sourceType: parts[0],
            contentType: parts[1],
        }
    } catch {
        return {}
    }
}

// Infer source type from URL patterns (fallback)
export function inferSourceFromUrl(url: string): SourceType | null {
    if (!url) return null

    // Detect IMAP source labels generated by the IMAP connector (format: imap:{account} / {folder} / {date} / {subject})
    if (url.startsWith('imap:')) return SourceType.IMAP

    const urlLower = url.toLowerCase()

    if (urlLower.includes('ads.google.com')) return SourceType.GOOGLE_ADS
    if (urlLower.includes('docs.google.com')) return SourceType.GOOGLE_DRIVE
    if (urlLower.includes('drive.google.com')) return SourceType.GOOGLE_DRIVE
    if (urlLower.includes('sheets.google.com')) return SourceType.GOOGLE_DRIVE
    if (urlLower.includes('slides.google.com')) return SourceType.GOOGLE_DRIVE
    if (urlLower.includes('mail.google.com') || urlLower.includes('gmail.com'))
        return SourceType.GMAIL
    if (urlLower.includes('chat.google.com')) return SourceType.GOOGLE_CHAT
    if (urlLower.includes('slack.com')) return SourceType.SLACK
    if (urlLower.includes('atlassian.net/spaces')) return SourceType.CONFLUENCE
    if (urlLower.includes('atlassian.net/jira')) return SourceType.JIRA
    if (urlLower.includes('github.com')) return SourceType.GITHUB
    if (urlLower.includes('fireflies.ai')) return SourceType.FIREFLIES
    if (urlLower.includes('linear.app')) return SourceType.LINEAR
    if (
        urlLower.includes('/remote.php/dav/') ||
        urlLower.includes('/apps/files/') ||
        urlLower.includes('nextcloud')
    )
        return SourceType.NEXTCLOUD

    return null
}

// Get icon from search result URL (main function for tool-message component)
export function getIconFromSearchResult(sourceUrl: string): string | null {
    if (!sourceUrl) return null

    // First, try to parse metadata from URL hash
    const metadata = parseUrlMetadata(sourceUrl)

    // Try to get icon from content_type if available
    if (metadata.contentType) {
        const sourceType = metadata.sourceType || inferSourceFromUrl(sourceUrl)
        if (sourceType) {
            const icon = getDocumentIconPath(sourceType, metadata.contentType)
            if (icon) return icon
        }
    }

    // Try to get icon from source_type in metadata
    if (metadata.sourceType) {
        const icon = getSourceIconPath(metadata.sourceType)
        if (icon) return icon
    }

    // Fallback: infer from URL patterns
    const inferredSourceType = inferSourceFromUrl(sourceUrl)
    if (inferredSourceType) {
        return getSourceIconPath(inferredSourceType)
    }

    return null
}

export function getSourceDisplayName(sourceType: SourceType) {
    const sourceDisplayNames: Record<string, string> = {
        [SourceType.GOOGLE_DRIVE]: 'Google Drive',
        [SourceType.GMAIL]: 'Gmail',
        [SourceType.GOOGLE_CHAT]: 'Google Chat',
        [SourceType.CONFLUENCE]: 'Confluence',
        [SourceType.JIRA]: 'Jira',
        [SourceType.SLACK]: 'Slack',
        [SourceType.GITHUB]: 'GitHub',
        [SourceType.LOCAL_FILES]: 'Files',
        [SourceType.WEB]: 'Web',
        [SourceType.HUBSPOT]: 'HubSpot',
        [SourceType.FIREFLIES]: 'Fireflies',
        [SourceType.CLICKUP]: 'ClickUp',
        [SourceType.NOTION]: 'Notion',
        [SourceType.LINEAR]: 'Linear',
        [SourceType.ONE_DRIVE]: 'OneDrive',
        [SourceType.SHARE_POINT]: 'SharePoint',
        [SourceType.OUTLOOK]: 'Outlook',
        [SourceType.OUTLOOK_CALENDAR]: 'Outlook Calendar',
        [SourceType.MS_TEAMS]: 'Teams',
        [SourceType.IMAP]: 'IMAP',
        [SourceType.NEXTCLOUD]: 'Nextcloud',
        [SourceType.PAPERLESS_NGX]: 'Paperless-ngx',
        [SourceType.GOOGLE_ADS]: 'Google Ads',
        [SourceType.DARWINBOX]: 'Darwinbox',
        [SourceType.WINDSHIFT]: 'Windshift',
        [SourceType.SNOWFLAKE]: 'Snowflake',
        [SourceType.ZENDESK]: 'Zendesk',
    }

    return sourceDisplayNames[sourceType]
}

export function getSourceTypeFromDisplayName(displayName: string): SourceType | null {
    const lower = displayName.toLowerCase()
    for (const sourceType of Object.values(SourceType)) {
        if (getSourceDisplayName(sourceType)?.toLowerCase() === lower) {
            return sourceType
        }
    }
    return null
}
