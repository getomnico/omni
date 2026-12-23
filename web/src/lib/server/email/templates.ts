import type { InviteEmailParams } from './types'

export function generateMagicLinkHtml(
    magicLinkUrl: string,
    email: string,
    isNewUser: boolean,
): string {
    const title = isNewUser ? 'Welcome to Omni' : 'Sign in to Omni'
    const message = isNewUser
        ? "Welcome to Omni! Click the link below to complete your account setup and access your company's search platform."
        : 'Click the link below to sign in to your Omni account.'

    return `
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>${title}</title>
    <style>
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Oxygen, Ubuntu, Cantarell, sans-serif;
            line-height: 1.6;
            color: #334155;
            max-width: 600px;
            margin: 0 auto;
            padding: 20px;
            background-color: #f8fafc;
        }
        .container {
            background-color: white;
            padding: 40px;
            border-radius: 8px;
            box-shadow: 0 1px 3px 0 rgba(0, 0, 0, 0.1);
        }
        .header {
            text-align: center;
            margin-bottom: 30px;
        }
        .logo {
            font-size: 28px;
            font-weight: 700;
            color: #2563eb;
            margin-bottom: 8px;
        }
        .title {
            font-size: 24px;
            font-weight: 600;
            color: #1e293b;
            margin: 0;
        }
        .message {
            color: #475569;
            margin: 24px 0;
            font-size: 16px;
        }
        .button-container {
            text-align: center;
            margin: 32px 0;
        }
        .button {
            display: inline-block;
            background-color: #2563eb;
            color: white;
            padding: 16px 32px;
            text-decoration: none;
            border-radius: 8px;
            font-weight: 600;
            font-size: 16px;
            transition: background-color 0.2s;
        }
        .button:hover {
            background-color: #1d4ed8;
        }
        .footer {
            margin-top: 40px;
            padding-top: 24px;
            border-top: 1px solid #e2e8f0;
            font-size: 14px;
            color: #64748b;
        }
        .link {
            word-break: break-all;
            color: #64748b;
            font-size: 12px;
            background-color: #f1f5f9;
            padding: 8px;
            border-radius: 4px;
            margin: 16px 0;
        }
        .security-note {
            background-color: #fef3c7;
            border: 1px solid #f59e0b;
            border-radius: 6px;
            padding: 12px;
            margin: 16px 0;
            font-size: 14px;
            color: #92400e;
        }
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <div class="logo">Omni</div>
            <h1 class="title">${title}</h1>
        </div>

        <p class="message">Hello,</p>

        <p class="message">${message}</p>

        <div class="button-container">
            <a href="${magicLinkUrl}" class="button">
                ${isNewUser ? 'Complete Setup' : 'Sign In to Omni'}
            </a>
        </div>

        <div class="security-note">
            This link will expire in 15 minutes for security reasons.
        </div>

        <p style="font-size: 14px; color: #64748b;">
            If the button doesn't work, you can copy and paste this link into your browser:
        </p>
        <div class="link">${magicLinkUrl}</div>

        <div class="footer">
            <p>If you didn't request this email, you can safely ignore it.</p>
            <p>This email was sent to <strong>${email}</strong></p>
            <p>Powered by Omni - Enterprise Search Platform</p>
        </div>
    </div>
</body>
</html>
		`
}

export function generateTestEmailHtml(email: string): string {
    return `
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>omni</title>
    <style>
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Oxygen, Ubuntu, Cantarell, sans-serif;
            line-height: 1.7;
            color: #1a1a1a;
            max-width: 560px;
            margin: 0 auto;
            padding: 40px 20px;
            background-color: #ffffff;
        }
        .logo-row {
            margin-bottom: 32px;
        }
        .logo-icon {
            width: 32px;
            height: 32px;
            vertical-align: middle;
            margin-right: 8px;
        }
        .logo-text {
            font-size: 22px;
            font-weight: 700;
            letter-spacing: -0.5px;
            color: #0a0a0a;
            vertical-align: middle;
        }
        @media (prefers-color-scheme: dark) {
            .logo-icon-light { display: none !important; }
            .logo-icon-dark { display: inline !important; }
        }
        .body-text {
            color: #374151;
            font-size: 15px;
            margin: 0 0 20px;
        }
        .check {
            display: inline-block;
            width: 20px;
            height: 20px;
            background-color: #0a0a0a;
            border-radius: 50%;
            text-align: center;
            line-height: 20px;
            color: #ffffff;
            font-size: 11px;
            margin-right: 8px;
            vertical-align: middle;
        }
        .status {
            font-size: 15px;
            font-weight: 500;
            color: #0a0a0a;
            margin: 32px 0;
            padding: 16px 0;
            border-top: 1px solid #e5e5e5;
            border-bottom: 1px solid #e5e5e5;
        }
        .divider {
            border: none;
            border-top: 1px solid #e5e5e5;
            margin: 40px 0 20px;
        }
        .footer {
            font-size: 12px;
            color: #9ca3af;
        }
        .footer a {
            color: #9ca3af;
        }
    </style>
</head>
<body>
    <div class="logo-row">
        <img src="https://getomni.co/assets/icons/omni-logo-256.png" alt="" class="logo-icon logo-icon-light" width="32" height="32">
        <img src="https://getomni.co/assets/icons/omni-logo-dark-256.png" alt="" class="logo-icon logo-icon-dark" width="32" height="32" style="display:none;">
        <span class="logo-text">omni</span>
    </div>

    <p class="body-text">This is a test email from your Omni instance.</p>

    <p class="body-text">If you're reading this, everything is working — Omni can now send transactional emails like login links and notifications.</p>

    <div class="status">
        <span class="check">&#10003;</span>
        Email provider connected
    </div>

    <hr class="divider">

    <p class="footer">
        Sent to ${email}
    </p>
</body>
</html>
		`
}

export function generateTestEmailText(email: string): string {
    return `
omni

This is a test email from your Omni instance.

If you're reading this, everything is working — Omni can now send transactional emails like login links and notifications.

---
Sent to ${email}
		`.trim()
}

export function generateMagicLinkText(
    magicLinkUrl: string,
    email: string,
    isNewUser: boolean,
): string {
    const title = isNewUser ? 'Welcome to Omni' : 'Sign in to Omni'
    const message = isNewUser
        ? "Welcome to Omni! Click the link below to complete your account setup and access your company's search platform."
        : 'Click the link below to sign in to your Omni account.'

    return `
${title}

Hello,

${message}

${isNewUser ? 'Complete Setup' : 'Sign In'}: ${magicLinkUrl}

This link will expire in 15 minutes for security reasons.

If you didn't request this email, you can safely ignore it.

This email was sent to ${email}

---
Powered by Omni - Enterprise Search Platform
		`.trim()
}

function escapeHtml(value: string): string {
    return value
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
}

export function generatePasswordResetHtml(
    resetUrl: string,
    email: string,
    expiresInMinutes: number,
): string {
    const url = escapeHtml(resetUrl)
    return `
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Reset your Omni password</title>
    <style>
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Oxygen, Ubuntu, Cantarell, sans-serif;
            line-height: 1.6;
            color: #1a1a1a;
            max-width: 560px;
            margin: 0 auto;
            padding: 40px 20px;
            background-color: #ffffff;
        }
        .title { font-size: 22px; font-weight: 600; margin: 0 0 20px; }
        .body-text { color: #374151; font-size: 15px; margin: 0 0 20px; }
        .button {
            display: inline-block;
            background-color: #0a0a0a;
            color: #ffffff !important;
            padding: 12px 24px;
            text-decoration: none;
            border-radius: 6px;
            font-weight: 600;
            font-size: 15px;
        }
        .link { word-break: break-all; font-size: 13px; color: #6b7280; }
        .footer {
            margin-top: 32px;
            padding-top: 16px;
            border-top: 1px solid #e5e5e5;
            font-size: 13px;
            color: #6b7280;
        }
    </style>
</head>
<body>
    <p class="title">Reset your Omni password</p>
    <p class="body-text">Someone asked to reset the password for ${escapeHtml(email)}. Use the button below to choose a new one. The link works once and expires in ${expiresInMinutes} minutes.</p>
    <p><a href="${url}" class="button">Choose a new password</a></p>
    <p class="body-text">If the button doesn't work, copy this link into your browser:</p>
    <p class="link">${url}</p>
    <div class="footer">
        <p>If you didn't ask for this, you can ignore this email. Your password stays the same.</p>
    </div>
</body>
</html>
`
}

function inviteBody(params: InviteEmailParams): string {
    return params.setsPassword
        ? `${params.invitedBy} added ${params.email} to Omni at ${params.appUrl}. Use the button below to choose a password and sign in. The link works once and expires in ${params.expiresInDays} days.`
        : `${params.invitedBy} added ${params.email} to Omni at ${params.appUrl}. Use the button below to sign in.`
}

export function generateInviteHtml(params: InviteEmailParams): string {
    const url = escapeHtml(params.url)
    const button = params.setsPassword ? 'Choose a password' : 'Sign in to Omni'
    return `
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>You've been added to Omni</title>
    <style>
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Oxygen, Ubuntu, Cantarell, sans-serif;
            line-height: 1.6;
            color: #1a1a1a;
            max-width: 560px;
            margin: 0 auto;
            padding: 40px 20px;
            background-color: #ffffff;
        }
        .title { font-size: 22px; font-weight: 600; margin: 0 0 20px; }
        .body-text { color: #374151; font-size: 15px; margin: 0 0 20px; }
        .button {
            display: inline-block;
            background-color: #0a0a0a;
            color: #ffffff !important;
            padding: 12px 24px;
            text-decoration: none;
            border-radius: 6px;
            font-weight: 600;
            font-size: 15px;
        }
        .link { word-break: break-all; font-size: 13px; color: #6b7280; }
        .footer {
            margin-top: 32px;
            padding-top: 16px;
            border-top: 1px solid #e5e5e5;
            font-size: 13px;
            color: #6b7280;
        }
    </style>
</head>
<body>
    <p class="title">You've been added to Omni</p>
    <p class="body-text">${escapeHtml(inviteBody(params))}</p>
    <p><a href="${url}" class="button">${button}</a></p>
    <p class="body-text">If the button doesn't work, copy this link into your browser:</p>
    <p class="link">${url}</p>
    <div class="footer">
        <p>If you weren't expecting this, you can ignore this email.</p>
    </div>
</body>
</html>
`
}

export function generateInviteText(params: InviteEmailParams): string {
    return `
You've been added to Omni

${inviteBody(params)}

${params.url}

If you weren't expecting this, you can ignore this email.
`.trim()
}

export function generatePasswordResetText(
    resetUrl: string,
    email: string,
    expiresInMinutes: number,
): string {
    return `
Reset your Omni password

Someone asked to reset the password for ${email}. Open the link below to choose a new one. The link works once and expires in ${expiresInMinutes} minutes.

${resetUrl}

If you didn't ask for this, you can ignore this email. Your password stays the same.
`.trim()
}
