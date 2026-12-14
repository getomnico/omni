import { alwaysAllowRefusal, matchingPrefix, suggestPrefix } from './command-policy.ts';
import { describeRun, runCommand } from './command-runner.ts';
import { realRoot, ToolError } from './paths.ts';
import { capContent, type CommandDecision, type CommandToolRequest, type ToolResult } from './protocol.ts';
import { type GrantLookup, lookup } from './tools.ts';

export interface ConfirmRequest {
    command: string;
    folderLabel: string;
    /** The prefix "Always allow" would store, or null when it can't be offered. */
    offeredPrefix: string | null;
    /** Why "Always allow" isn't offered, when it isn't. */
    noPrefixReason: string | null;
    /** Aborted when the workspace stops waiting, so the question can be taken away. */
    signal: AbortSignal;
}

export type ConfirmAnswer = { run: false } | { run: true; alwaysAllow: boolean };

export interface CommandDeps {
    getGrant: GrantLookup;
    /** The app's own question to the user, for commands no stored prefix covers. */
    confirm: (request: ConfirmRequest) => Promise<ConfirmAnswer>;
    allowPrefix: (rootId: string, prefix: string) => void;
}

export type CommandOutcome = 'allowed-by-prefix' | 'confirmed' | 'declined' | 'refused';

export interface CommandResult {
    result: ToolResult;
    outcome: CommandOutcome;
    exitCode: number | null;
}

function refused(
    request: CommandToolRequest,
    error: string,
    outcome: CommandOutcome,
    decision: CommandDecision | null = null,
): CommandResult {
    return { result: { id: request.id, ok: false, content: null, error, command: decision }, outcome, exitCode: null };
}

/**
 * Runs a command in a shared folder. A command no "always allow" prefix covers needs the user's
 * answer on this device, whatever the workspace says, so a compromised workspace can't run one silently.
 */
export async function executeCommand(
    request: CommandToolRequest,
    deps: CommandDeps,
    signal: AbortSignal,
): Promise<CommandResult> {
    let grant;
    try {
        grant = lookup(deps.getGrant, request.rootId);
    } catch (err) {
        return refused(request, (err as Error).message, 'refused');
    }
    if (grant.readOnly) return refused(request, `${grant.label} is shared read-only, so commands can't run in it`, 'refused');
    if (!grant.allowCommands)
        return refused(
            request,
            `Commands are turned off for ${grant.label}. The user can turn them on in the desktop app under File → Local folders.`,
            'refused',
        );

    const { command, timeoutSeconds } = request.input;
    let outcome: CommandOutcome = 'allowed-by-prefix';
    const prefix = matchingPrefix(command, grant.commandPrefixes);
    let decision: CommandDecision = {
        decision: 'allowed_by_prefix',
        prefix,
        decided_at: new Date().toISOString(),
        exit_code: null,
    };
    if (prefix === null) {
        const offeredPrefix = suggestPrefix(command);
        const answer = await deps.confirm({
            command,
            folderLabel: grant.label,
            offeredPrefix,
            noPrefixReason: offeredPrefix === null ? alwaysAllowRefusal(command) : null,
            signal,
        });
        // Stopped before the user answered: nobody decided, so there's nothing to record.
        if (signal.aborted) return refused(request, 'Stopped before the command ran', 'declined');
        const decidedAt = new Date().toISOString();
        if (!answer.run)
            return refused(request, 'The user chose not to run this command', 'declined', {
                decision: 'declined',
                prefix: null,
                decided_at: decidedAt,
                exit_code: null,
            });
        if (answer.alwaysAllow && offeredPrefix !== null) deps.allowPrefix(grant.rootId, offeredPrefix);
        outcome = 'confirmed';
        decision = { decision: 'approved', prefix: null, decided_at: decidedAt, exit_code: null };
    }

    let cwd: string;
    try {
        // The folder may have been removed or changed while the user was deciding.
        grant = lookup(deps.getGrant, request.rootId);
        if (!grant.allowCommands) throw new ToolError(`Commands were turned off for ${grant.label}`);
        cwd = await realRoot(grant);
    } catch (err) {
        return refused(
            request,
            err instanceof ToolError ? err.message : "The folder couldn't be opened",
            'refused',
            decision,
        );
    }

    const run = await runCommand({ command, cwd, timeoutSeconds, signal });
    const exitCode = run.end.kind === 'exited' ? run.end.code : null;
    return {
        result: {
            id: request.id,
            ok: true,
            content: capContent(describeRun(run, timeoutSeconds)),
            error: null,
            command: { ...decision, exit_code: exitCode },
        },
        outcome,
        exitCode,
    };
}
