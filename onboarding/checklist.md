# moon_baby — New User Onboarding Checklist

Use this checklist for every new user added to the system. Complete each step in order.

---

## Before Inviting the User

- [ ] User added to `docs-local/user-tracker.csv` with name, contact, and invite date
- [ ] Baby info collected: name, date of birth
- [ ] User's preferred agent persona noted (default: "warm and encouraging")
- [ ] Preferred sources noted (default: AAP)
- [ ] Newsletter frequency preference noted (default: weekly)

---

## Provisioning (Founder-run, until `provision_user.py` is built)

- [ ] User record created in database (or staging equivalent)
- [ ] `chat_id` slot registered to user (or new Telegram bot provisioned if still on PoC stack)
- [ ] Google OAuth link sent to user and token stored
- [ ] System prompt parameterized with user's baby info and preferences
- [ ] Test message sent from founder account → agent responds correctly

---

## User Onboarding Steps (What the user does)

1. [ ] User installs Wispr (if not already)
2. [ ] User is added to Telegram bot (or invited to chat)
3. [ ] User completes Google OAuth (if applicable)
4. [ ] User receives welcome message from agent
5. [ ] User sends their first test voice memo
6. [ ] Founder confirms the log was parsed and stored correctly

---

## Post-Onboarding Check (48 hours after first log)

- [ ] User has logged at least 3 events
- [ ] No parsing errors reported
- [ ] User understands how to trigger end-of-day summary
- [ ] User added to newsletter distribution (if applicable)
- [ ] `onboarding_date` and `first_log_date` updated in `docs-local/user-tracker.csv`

---

## Notes

- If the user hits an error during onboarding, log it in the `notes` column of the tracker
- If Google OAuth fails, the agent can still work without calendar/email access — note this in the tracker and follow up
- After Alpha, this checklist should be fully automated via `scripts/provision_user.py`
