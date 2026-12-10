export interface ContractChatData {
    messageCount: number
}

export function isContractChatData(value: unknown): value is ContractChatData {
    return (
        typeof value === 'object' &&
        value !== null &&
        'messageCount' in value &&
        typeof value.messageCount === 'number'
    )
}
