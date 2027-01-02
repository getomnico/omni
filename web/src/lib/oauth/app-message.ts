/** The wording for a missing OAuth app. Every place that asks for the app uses it. */

export interface OAuthAppMessage {
    title: string
    description: string
}

export function askAdminToAddOAuthApp(displayName: string): string {
    return `Ask an admin to add the ${displayName} OAuth app.`
}

export function missingOAuthAppMessage(displayName: string, isAdmin: boolean): OAuthAppMessage {
    return isAdmin
        ? {
              title: `Add the ${displayName} OAuth app`,
              description: `People use their own ${displayName} account for ${displayName} tools. Add the OAuth app first. Then people can sign in.`,
          }
        : {
              title: `${displayName} sign-in is not ready`,
              description: askAdminToAddOAuthApp(displayName),
          }
}
