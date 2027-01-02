-- Desktop sessions count as having passed the user's second factor, which is only true for
-- devices allowed after the user had one. Turning on a first factor now signs out the devices
-- allowed before it; this does the same for users who already have a factor.
UPDATE devices
SET revoked_at = NOW()
FROM (
    SELECT user_id, MIN(created_at) AS since
    FROM (
        SELECT user_id, created_at FROM user_totp
        UNION ALL
        SELECT user_id, created_at FROM user_passkeys
    ) factors
    GROUP BY user_id
) first_factor
WHERE devices.user_id = first_factor.user_id
  AND devices.revoked_at IS NULL
  AND devices.created_at < first_factor.since;
