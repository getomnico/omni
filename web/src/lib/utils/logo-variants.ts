import anthropicIcon from '$lib/images/icons/anthropic.svg'
import anthropicDarkIcon from '$lib/images/icons/anthropic-dark.svg'
import awsIcon from '$lib/images/icons/aws.svg'
import awsDarkIcon from '$lib/images/icons/aws-dark.svg'
import cohereIcon from '$lib/images/icons/cohere.svg'
import cohereDarkIcon from '$lib/images/icons/cohere-dark.svg'
import githubIcon from '$lib/images/icons/github.svg'
import githubDarkIcon from '$lib/images/icons/github-dark.svg'
import jinaIcon from '$lib/images/icons/jina.svg'
import jinaDarkIcon from '$lib/images/icons/jina-dark.svg'
import linearIcon from '$lib/images/icons/linear.svg'
import linearDarkIcon from '$lib/images/icons/linear-dark.svg'
import notionIcon from '$lib/images/icons/notion.svg'
import notionDarkIcon from '$lib/images/icons/notion-dark.svg'
import oktaIcon from '$lib/images/icons/okta.svg'
import oktaDarkIcon from '$lib/images/icons/okta-dark.svg'
import openaiIcon from '$lib/images/icons/openai.svg'
import openaiDarkIcon from '$lib/images/icons/openai-dark.svg'

// Logos drawn in near-black or deep colours disappear on the dark canvas, so each gets a
// recoloured file for dark mode. Keyed by the light file's URL.
const DARK_LOGO_VARIANTS: Record<string, string> = {
    [anthropicIcon]: anthropicDarkIcon,
    [awsIcon]: awsDarkIcon,
    [cohereIcon]: cohereDarkIcon,
    [githubIcon]: githubDarkIcon,
    [jinaIcon]: jinaDarkIcon,
    [linearIcon]: linearDarkIcon,
    [notionIcon]: notionDarkIcon,
    [oktaIcon]: oktaDarkIcon,
    [openaiIcon]: openaiDarkIcon,
}

export function darkLogoVariant(src: string): string | null {
    return DARK_LOGO_VARIANTS[src] ?? null
}
