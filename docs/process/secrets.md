<!-- Managed by harkers/repo-standards at revision fa5ca13d. Use .repo-standards.yml overrides instead of editing this header away. -->

# Secrets and Credentials Standard

Owner brief, 2026-12-01: **Infisical (`infisical.harker.systems`) is the authoritative secrets store for
the Software Factory and its infrastructure.** New repositories and services start there. Existing
consumers move one at a time; until a credential has moved, its recorded current store stays in use.
This file is the canonical policy. The migration state and inventory are in the Harker Knowledge vault
(`02-Infrastructure/Central secrets migration.md`) and
[zeus-infra issue 73](https://forge.harker.systems/vulcan/zeus-infra/issues/73), not here.

## Rules for anything new

1. **No secret in a repository, issue, pull request, log, note, prompt, command argument or image.**
   Record the secret's name and where it lives, never its value.
2. **Machine authentication, one identity per role and service.** Use the workload's own Infisical
   machine identity (OIDC or workload identity where the platform supports it, otherwise Universal Auth
   with short-lived access tokens). Never share an identity between implementer, reviewer, coordinator,
   administrator, runner, deployment and application roles.
3. **Least privilege.** An identity reads only the project it needs, with the organisation role
   `no-access`. The free edition cannot restrict by path, so a separation that matters needs its own
   project.
4. **The bootstrap credential is the only secret held outside Infisical**, in one of three places:
   - an unattended host service: a file readable only by the service account that uses it, placed over a
     protected channel. No interactive Keychain prompt, no owner credential, no world-readable `.env`;
   - CI: a repository-scoped Forgejo Actions secret holding one machine identity's credential, used by
     that repository's jobs only;
   - a tool the owner runs on the Mac: the owner's Keychain (owner decision 2026-10-25).
5. **Prefer an operation to a value.** Where a wrapper can perform the call, the caller (an agent in
   particular) does not receive the credential.
6. **Fail closed.** If Infisical is unreachable or refuses, the operation fails with a clear, non-secret
   message. No persistent or on-disk copy of a fetched secret, and no fallback to another identity, above
   all never to the owner's. A service may hold a value in memory for its own lifetime.
7. **Rotation without code changes**: consumers fetch by name. A service that reads a secret at start-up
   picks up a new value when restarted.
8. **Prove it before retiring the old copy**: the consumer works unattended and after a restart, and an
   unrelated identity is refused.

## Moving an existing credential

Writing and merging code that uses Infisical is routine. Importing, rotating or revoking a live
credential, or switching a production consumer, is execution and needs the authorisation that
`docs/process/delivery-governance.md` requires for it.

## Forgejo delivery credentials

The shared tool is `sf-secrets`:
[zeus-infra `sfsecrets/`](https://forge.harker.systems/vulcan/zeus-infra/src/branch/main/sfsecrets/README.md).
Use it rather than writing another retrieval path. It is available on a host only once that host has been
commissioned. Zen was commissioned on 2026-12-01. **Until delivery has moved to Zen's role accounts, the `forgejo-sf-agent`,
`-reviewer` and `-coordinator` Keychain items stay in use on the Mac**, one role each. The vault note says which
hosts are commissioned.

**Provider sign-in tokens (a narrow exception to rule 5).** An AI tool needs its own provider session to run. The
exception covers only a session or sign-in token issued by that provider's own supported sign-in flow, including a
provider's documented long-lived sign-in token for unattended use. It does not cover API keys billed per use, forge
tokens, Infisical credentials or any other secret. The token belongs to one role: it is stored either in the tool's
native store, readable only by that role's operating-system account, or in that role's own Infisical project, and it
is listed in the inventory with its owner, expiry and rotation. A token delivered as an environment variable is
inherited by the commands the agent runs, so the agent can read it: that is an accepted risk for this one credential
only. The launch wrapper sets it for the agent process alone, the account holds no other role's credential, and it
never appears in logs, arguments, prompts or files other than its store.

## What stays outside Infisical

Provider-managed OAuth sessions, non-exportable keys, the credentials needed to recover Infisical
itself (they must never depend on it), TLS private keys managed by their own issuer, and runner
registrations. Each exception is listed with its reason in the inventory.
