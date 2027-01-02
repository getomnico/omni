<script lang="ts">
    import GoogleWorkspaceSetup from '$lib/components/google-workspace-setup.svelte'
    import GoogleAdsConnectorSetup from '$lib/components/google-ads-connector-setup.svelte'
    import AtlassianConnectorSetup from '$lib/components/atlassian-connector-setup.svelte'
    import SlackConnectorSetup from '$lib/components/slack-connector-setup.svelte'
    import HubspotConnectorSetup from '$lib/components/hubspot-connector-setup.svelte'
    import SalesforceConnectorSetup from '$lib/components/salesforce-connector-setup.svelte'
    import SnowflakeConnectorSetup from '$lib/components/snowflake-connector-setup.svelte'
    import FirefliesConnectorSetup from '$lib/components/fireflies-connector-setup.svelte'
    import ImapConnectorSetup from '$lib/components/imap-connector-setup.svelte'
    import MicrosoftConnectorSetup from '$lib/components/microsoft-connector-setup.svelte'
    import WebConnectorSetupDialog from '$lib/components/web-connector-setup-dialog.svelte'
    import FilesystemConnectorSetupDialog from '$lib/components/filesystem-connector-setup-dialog.svelte'
    import ClickupConnectorSetup from '$lib/components/clickup-connector-setup.svelte'
    import NotionConnectorSetup from '$lib/components/notion-connector-setup.svelte'
    import LinearConnectorSetup from '$lib/components/linear-connector-setup.svelte'
    import GithubConnectorSetup from '$lib/components/github-connector-setup.svelte'
    import PaperlessConnectorSetup from '$lib/components/paperless-connector-setup.svelte'
    import ZendeskConnectorSetup from '$lib/components/zendesk-connector-setup.svelte'
    import NextcloudConnectorSetup from '$lib/components/nextcloud-connector-setup.svelte'
    import DarwinboxConnectorSetup from '$lib/components/darwinbox-connector-setup.svelte'
    import type { OAuthAppStatus } from '$lib/types/oauth-app'

    interface Props {
        /** The connector id whose setup is open, or null. */
        active: string | null
        googleDwdEnabled: boolean
        googleAdsOAuthApp: OAuthAppStatus | null
        oauthRedirectUri: string
        onSuccess: () => void
        onCancel: () => void
    }

    let {
        active,
        googleDwdEnabled,
        googleAdsOAuthApp,
        oauthRedirectUri,
        onSuccess,
        onCancel,
    }: Props = $props()
</script>

{#if googleDwdEnabled}
    <GoogleWorkspaceSetup open={active === 'google'} {onSuccess} {onCancel} />
{/if}

<GoogleAdsConnectorSetup
    open={active === 'google_ads'}
    oauthApp={googleAdsOAuthApp}
    {onSuccess}
    {onCancel} />

<AtlassianConnectorSetup open={active === 'atlassian'} {onSuccess} {onCancel} />

<SlackConnectorSetup open={active === 'slack'} {onSuccess} {onCancel} />

<WebConnectorSetupDialog open={active === 'web'} {onSuccess} {onCancel} />

<FilesystemConnectorSetupDialog open={active === 'filesystem'} {onSuccess} {onCancel} />

<HubspotConnectorSetup open={active === 'hubspot'} {onSuccess} {onCancel} />

<SalesforceConnectorSetup open={active === 'salesforce'} {onSuccess} {onCancel} />

<SnowflakeConnectorSetup open={active === 'snowflake'} {onSuccess} {onCancel} />

<FirefliesConnectorSetup open={active === 'fireflies'} {onSuccess} {onCancel} />

<ImapConnectorSetup open={active === 'imap'} {onSuccess} {onCancel} />

<MicrosoftConnectorSetup open={active === 'microsoft'} {oauthRedirectUri} {onSuccess} {onCancel} />

<ClickupConnectorSetup open={active === 'clickup'} {onSuccess} {onCancel} />

<NotionConnectorSetup open={active === 'notion'} {onSuccess} {onCancel} />

<LinearConnectorSetup open={active === 'linear'} {onSuccess} {onCancel} />

<GithubConnectorSetup open={active === 'github'} {onSuccess} {onCancel} />

<PaperlessConnectorSetup open={active === 'paperless_ngx'} {onSuccess} {onCancel} />

<NextcloudConnectorSetup open={active === 'nextcloud'} {onSuccess} {onCancel} />

<ZendeskConnectorSetup open={active === 'zendesk'} {onSuccess} {onCancel} />

<DarwinboxConnectorSetup open={active === 'darwinbox'} {onSuccess} {onCancel} />
