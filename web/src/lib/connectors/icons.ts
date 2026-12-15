import { Cloud, Globe, HardDrive, Mail, Plug } from '@lucide/svelte'
import type { Component } from 'svelte'
import googleLogo from '$lib/images/icons/google.svg'
import googleAdsLogo from '$lib/images/icons/google-ads.svg'
import darwinboxLogo from '$lib/images/icons/darwinbox.jpg'
import slackLogo from '$lib/images/icons/slack.svg'
import atlassianLogo from '$lib/images/icons/atlassian.svg'
import hubspotLogo from '$lib/images/icons/hubspot.svg'
import salesforceLogo from '$lib/images/icons/salesforce.svg'
import snowflakeLogo from '$lib/images/icons/snowflake.svg'
import zendeskLogo from '$lib/images/icons/zendesk.svg'
import firefliesLogo from '$lib/images/icons/fireflies.svg'
import microsoftLogo from '$lib/images/icons/microsoft.svg'
import clickupLogo from '$lib/images/icons/clickup.svg'
import notionLogo from '$lib/images/icons/notion.svg'
import linearLogo from '$lib/images/icons/linear.svg'
import githubLogo from '$lib/images/icons/github.svg'
import nextcloudLogo from '$lib/images/icons/nextcloud.svg'
import paperlessLogo from '$lib/images/icons/paperless.svg'
import imapLogo from '$lib/images/icons/imap.svg'
import windshiftLogo from '$lib/images/icons/windshift.png'

/** Logos by connector id, e.g. `google` for the connector behind Drive, Gmail and Chat. */
const CONNECTOR_ICONS: Record<string, string> = {
    google: googleLogo,
    google_ads: googleAdsLogo,
    darwinbox: darwinboxLogo,
    slack: slackLogo,
    atlassian: atlassianLogo,
    hubspot: hubspotLogo,
    salesforce: salesforceLogo,
    snowflake: snowflakeLogo,
    zendesk: zendeskLogo,
    fireflies: firefliesLogo,
    microsoft: microsoftLogo,
    clickup: clickupLogo,
    notion: notionLogo,
    linear: linearLogo,
    github: githubLogo,
    nextcloud: nextcloudLogo,
    paperless_ngx: paperlessLogo,
    imap: imapLogo,
    windshift: windshiftLogo,
}

const CONNECTOR_FALLBACK_ICONS: Record<string, Component<{ class?: string }>> = {
    web: Globe,
    filesystem: HardDrive,
    imap: Mail,
    paperless_ngx: HardDrive,
    nextcloud: Cloud,
}

export function connectorIcon(connectorId: string): string | null {
    return CONNECTOR_ICONS[connectorId] ?? null
}

export function connectorFallbackIcon(connectorId: string | null): Component<{ class?: string }> {
    return (connectorId && CONNECTOR_FALLBACK_ICONS[connectorId]) || Plug
}

/** Connectors whose logo is black, so it needs inverting on a dark background. */
const MONOCHROME_CONNECTORS: ReadonlySet<string> = new Set(['github', 'linear'])

export function connectorIconInvertsOnDark(connectorId: string): boolean {
    return MONOCHROME_CONNECTORS.has(connectorId)
}
