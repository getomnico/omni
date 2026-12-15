import anthropicIcon from '$lib/images/icons/anthropic.svg'
import openaiIcon from '$lib/images/icons/openai.svg'
import awsIcon from '$lib/images/icons/aws.svg'
import geminiIcon from '$lib/images/icons/gemini.svg'
import azureIcon from '$lib/images/icons/azure.svg'
import googleIcon from '$lib/images/icons/google.svg'

export type LlmProviderType =
    | 'openai_compatible'
    | 'anthropic'
    | 'bedrock'
    | 'openai'
    | 'gemini'
    | 'azure_foundry'
    | 'vertex_ai'

export interface LlmProviderMeta {
    label: string
    description: string
    icon: string | null
}

export const LLM_PROVIDER_META: Record<LlmProviderType, LlmProviderMeta> = {
    anthropic: {
        label: 'Anthropic Claude',
        description: 'Claude models via the Anthropic API',
        icon: anthropicIcon,
    },
    openai: {
        label: 'OpenAI',
        description: 'GPT and o-series models via the OpenAI API',
        icon: openaiIcon,
    },
    bedrock: {
        label: 'AWS Bedrock',
        description: 'Access models through AWS Bedrock with IAM auth',
        icon: awsIcon,
    },
    openai_compatible: {
        label: 'OpenAI Compatible',
        description: 'Use Ollama, vLLM, or another OpenAI-compatible API.',
        icon: null,
    },
    gemini: {
        label: 'Google Gemini',
        description: 'Gemini models via the Google AI API',
        icon: geminiIcon,
    },
    azure_foundry: {
        label: 'Azure AI Foundry',
        description: 'OpenAI and Claude models via Azure AI Foundry',
        icon: azureIcon,
    },
    vertex_ai: {
        label: 'Google Cloud Vertex AI',
        description: 'Claude and Gemini models via Google Cloud Vertex AI',
        icon: googleIcon,
    },
}

export const LLM_PROVIDER_TYPES: LlmProviderType[] = [
    'openai_compatible',
    'anthropic',
    'openai',
    'gemini',
    'azure_foundry',
    'bedrock',
    'vertex_ai',
]

/** Types a workspace can connect more than once, each with its own endpoint. */
export const MULTI_INSTANCE_LLM_PROVIDER_TYPES: LlmProviderType[] = ['openai_compatible']

/** Black logos that need inverting on a dark background. */
export const MONOCHROME_LLM_PROVIDER_TYPES: LlmProviderType[] = ['openai', 'anthropic']

export function isLlmProviderType(value: string): value is LlmProviderType {
    return (LLM_PROVIDER_TYPES as string[]).includes(value)
}

export interface LlmProviderFormState {
    id?: string
    name: string
    providerType: LlmProviderType
    apiKey: string
    apiUrl: string
    regionName: string
    projectId: string
    visionMode: string
}

export function emptyLlmProviderForm(type: LlmProviderType): LlmProviderFormState {
    return {
        name: LLM_PROVIDER_META[type].label,
        providerType: type,
        apiKey: '',
        apiUrl: '',
        regionName: '',
        projectId: '',
        visionMode: 'auto',
    }
}
