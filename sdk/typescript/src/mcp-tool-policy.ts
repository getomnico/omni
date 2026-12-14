export type McpToolMode = 'read' | 'write';

/**
 * Which MCP tools a connector exposes, and with which mode.
 *
 * A tool that is not exposed is left out of the manifest and cannot be
 * dispatched. Tools the server marks `destructiveHint: true` are left out
 * unless named in `allowedTools` or `allowedDestructiveTools`. Tools without
 * `readOnlyHint: true` are write tools (they need approval) unless
 * `modeOverrides` says otherwise, for vendors that mark tools wrong.
 */
export interface McpToolPolicy {
  /** When set, only these tools are exposed. */
  allowedTools?: readonly string[];
  hiddenTools?: readonly string[];
  allowedDestructiveTools?: readonly string[];
  modeOverrides?: Readonly<Record<string, McpToolMode>>;
}

export interface McpToolHints {
  readOnlyHint?: boolean;
  destructiveHint?: boolean;
}

/** The tool's mode, or null when the policy does not expose it. */
export function mcpToolMode(
  policy: McpToolPolicy,
  name: string,
  hints: McpToolHints | undefined
): McpToolMode | null {
  if (policy.hiddenTools?.includes(name)) {
    return null;
  }
  const inAllowlist = policy.allowedTools?.includes(name) ?? false;
  if (policy.allowedTools !== undefined && !inAllowlist) {
    return null;
  }
  const readOnly = hints?.readOnlyHint === true;
  const explicitlyAllowed =
    inAllowlist || (policy.allowedDestructiveTools?.includes(name) ?? false);
  if (hints?.destructiveHint === true && !readOnly && !explicitlyAllowed) {
    return null;
  }
  const override = policy.modeOverrides?.[name];
  if (override !== undefined) {
    return override;
  }
  return readOnly ? 'read' : 'write';
}
