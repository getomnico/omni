import { app, safeStorage } from 'electron';
import { readFileSync, rmSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { CloudWorkspace } from './sign-in';

/**
 * The signed-in workspace. Its address and slug go in a plain file; the device token is encrypted
 * with safeStorage (Keychain, DPAPI or the Linux secret store) in a file of its own.
 */
export interface Account extends CloudWorkspace {
    deviceId: string;
    deviceToken: string;
}

const accountPath = () => join(app.getPath('userData'), 'account.json');
const tokenPath = () => join(app.getPath('userData'), 'device-token');

export class SecureStorageError extends Error {}

export async function loadAccount(): Promise<Account | null> {
    let stored: unknown;
    let encrypted: Buffer;
    try {
        stored = JSON.parse(readFileSync(accountPath(), 'utf8'));
        encrypted = readFileSync(tokenPath());
    } catch {
        return null;
    }
    const { origin, slug, deviceId } = (stored ?? {}) as Record<string, unknown>;
    if (typeof origin !== 'string' || typeof slug !== 'string' || typeof deviceId !== 'string')
        return null;
    if (!(await safeStorage.isAsyncEncryptionAvailable())) return null;
    try {
        const { result, shouldReEncrypt } = await safeStorage.decryptStringAsync(encrypted);
        const account = { origin, slug, deviceId, deviceToken: result };
        if (shouldReEncrypt) await saveAccount(account);
        return account;
    } catch {
        return null;
    }
}

export async function saveAccount(account: Account): Promise<void> {
    if (!(await safeStorage.isAsyncEncryptionAvailable())) {
        throw new SecureStorageError("Omni can't store your sign-in securely on this computer.");
    }
    writeFileSync(tokenPath(), await safeStorage.encryptStringAsync(account.deviceToken), {
        mode: 0o600,
    });
    const { origin, slug, deviceId } = account;
    writeFileSync(accountPath(), JSON.stringify({ origin, slug, deviceId }, null, 2), {
        mode: 0o600,
    });
}

export function clearAccount(): void {
    rmSync(tokenPath(), { force: true });
    rmSync(accountPath(), { force: true });
}
