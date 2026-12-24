# Phase 24 — private hosted newsroom staging

This is a temporary private test environment, **not a production CMS cutover**.
The existing publication, membership database, Pages workflow, CDN, production
engine and DNS remain unchanged. Do not merge the draft PR to use this stage.

## Isolated database

The approved separate Supabase project in the existing organization is
[tct-newsroom-staging](https://supabase.com/dashboard/project/utnmiraoegzopctpzxdg)
(project ref `utnmiraoegzopctpzxdg`, US East). Its quoted additional project fee
was $0/month. It is subject to Supabase's Free-plan limits and inactivity pause.
The five reviewed newsroom migrations are installed. The database started with
no operators, editor/media/publishing backends, draft revisions or approval
events, and with RLS enabled and no direct private-schema access for API roles.
The production membership project is forbidden by the launcher. The staging
project ref is pinned; any other project URL fails closed.

Supabase's security advisor flags intentionally executable SECURITY DEFINER
RPCs, including machine-scoped readers, and deny-by-default private tables with
RLS but no policies. The anonymous and unlisted authenticated editor-access
calls were tested against the real empty project and denied. No general API-role
access to the private tables is required. Continue to review scoped RPC and
Storage authorization before activating other roles.

## 1. Create the temporary private host

Open the [draft branch](https://github.com/andrewdobrow/tc-today/tree/newsroom/phase-1-shadow-editor)
in GitHub. Choose **Code → Codespaces → New with options** (or use the Codespaces
menu). Select the `TCT private newsroom staging` dev container, a 2-core machine,
and confirm your billing budget stops usage at the included allowance before
creating. Codespaces has its own compute/storage allowances, separate from
Actions. Do not authorize any paid overage. Stop the codespace when not using it;
this is not intended as an always-on production hosting solution.

Wait for dependencies to finish installing and open the terminal in the
Codespace, not your local Windows repo. Run this once on the reviewed clean
draft branch:

```sh
python -B newsroom/remote/hosted_staging.py prepare --root . --expected-source "$(git rev-parse HEAD)"
```

This prepares a separate owner-only directory outside the worktree, verifies
the exact tracked snapshot, replays the reviewed final-render migration locally,
audits the archive, builds and verifies a private artifact, and confirms the
public-route bytes, sponsor rules and Real Infusions gallery over loopback HTTP.
No git remote is retained. The actual staging generation, audit digest and
server-key hash are recorded in the private receipt. No requests are made to
production. The receipt is safe to share; **never share editor.key, passwords,
service-role secrets or the Codespace's GitHub token**. Preparation is a
one-time operation; do not delete or rebuild an existing workspace casually.

## 2. Create the test operator

In the staging Supabase project's Authentication settings, disable self-signup
before activating access. Under Authentication → Users, create your own staging
email/password user (only your authorized tester, not a copied production
membership user). Enter the password only in the dashboard. Copy the user's UUID.
Obtain the project's **publishable** key (`sb_publishable_…`) from its API settings.
Never use a secret/service-role key. In the Codespace run:

```sh
python -B newsroom/remote/hosted_staging.py configure \
  --project-url https://utnmiraoegzopctpzxdg.supabase.co \
  --public-key 'PASTE_PUBLISHABLE_KEY' \
  --operator-id 'PASTE_AUTH_USER_UUID'
```

The command writes a private activation SQL file. It does not contact Supabase
or grant access by itself. Review the generated SQL and run it **only** in the
staging project's SQL editor; alternatively give the connected assistant the
Auth user UUID and receipt (generation and key SHA-256), and it can apply the
same reviewed first-activation transaction after verifying the target. It requires
an existing Auth user and no existing operator/backend rows. It enables the
single named sandbox publisher with the specific editor generation and hash,
not a wildcard or a service-role key. It does not authorize production writes.

## 3. Start and test

Make sure port 8766 is forwarded with **Private** visibility in the remote
Ports panel, then:

```sh
python -B newsroom/remote/hosted_staging.py serve
```

Use the printed private HTTPS address. The server listens only on loopback and
requires the exact Codespaces host/origin, a private forwarded port and a
Supabase-authorized operator. The launcher uses the GitHub CLI to confirm the
port inventory and stops the server if it cannot confirm private visibility;
do not bypass this check. Codespaces itself requires GitHub authentication.
Codespaces forwards the HTTP Host as localhost:8766. The isolated control
launcher adapts only the exact HTTPS forwarded hostname from a loopback
request. For a POST only, it translates the exact rewritten local HTTP
Origin back to the verified HTTPS origin if and only if the browser sends
both an exact same-HTTPS-origin Referer and `Sec-Fetch-Site: same-origin`.
The frozen editor's exact Origin gate remains in place. Cookies and
authentication are not changed.
A launcher-only maintenance update can be pulled without rebuilding the
immutable prepared snapshot or reactivating the database.
The editor separately requires the staging Supabase login. The terminal stays
open while the server runs.

Check sign-in, sign-out, rejection of an unlisted account, rich-text drafts,
reload and shared draft persistence, image and gallery ordering (Real Infusions
has five images), review and approval behavior. Approved drafts remain in this
staging database. Do not deploy or apply them to the live website. New shared
media upload and Bunny delivery are intentionally disabled; a private staging
Storage bucket and a separate narrowly scoped media machine account must be
configured and independently tested before enabling new uploads. Existing
article and gallery images remain testable.

**Real host and authorized sign-in are acceptance criteria**: the offline CI
test alone does not establish that Codespaces forwarding, Supabase Auth,
draft persistence or gallery editing work end to end in the actual environment.
Stop the temporary host after testing. No DNS/Cloudflare/Bunny changes and no
production deployment are part of this phase.



## Phase 25 — private media and code-only refresh

The isolated staging project can use a dedicated private Storage bucket named
`tct-newsroom-private`, private visibility, 16 MiB maximum object size, and
explicit JPEG/PNG/WebP MIME allowlist. Create it through Storage administration,
and create a separate confirmed Auth account with a unique email and password.
Never add the machine as an editor or give it a service-role key. The existing
migration guards the bucket and limits the machine to immutable reserved
object names. A staging administrator verifies its identity and bucket rules
before enabling the single `media_backend` row; a conservative 128 MiB staging
byte ceiling includes original and preview bytes. Do not change the bucket
to public or add new permissive Storage policies.

To update the already prepared CMS without rerendering or replacing its public
snapshot, stop the old server, pull the reviewed draft branch, and run:

```sh
python -B newsroom/remote/hosted_staging.py   --workspace ~/.local/share/tct-newsroom-hosted-staging-v2 refresh   --root . --expected-source "$(git rev-parse HEAD)"
```

The refresh requires an ancestor relationship and only bounded changed
nonpublic implementation/test/workflow files. It copies the old rendered
source into a new isolated repository, applies the exact code diff, verifies
the old and new public artifacts byte-for-byte, and prepares a new reviewed
receipt. Both workspaces are retained. Share only the `TCT_HOSTED_REFRESH`
receipt, not secret files. The staging database administrator must apply the
guarded generation/key compare-and-swap in the generated refresh SQL only
after verifying the matching receipts. Existing shared drafts and revisions
are untouched; no approvals, publication or source-refresh authority may
exist. The old generation is no longer authorized after activation.

Once both the machine and refreshed editor are enabled, start the remote
editor with:

```sh
python -B newsroom/remote/hosted_staging.py   --workspace ~/.local/share/tct-newsroom-hosted-staging-v2 serve   --media-machine-id 'VERIFIED_MACHINE_UUID'
```

Enter the media account email and hidden password only in the interactive
Codespace terminal. The launcher authenticates that exact separate account
against the staging project and verifies the machine authorization RPC before
starting. Credentials are passed only to the running editor process; no secret
file, CLI password argument or GitHub secret is required. This staging editor
may upload and display private media, save draft hero/carousel selections,
and reopen drafts. Bunny delivery remains off, so new private media cannot
be publicly delivered or approved for release. Test uploads, duplicates,
previews, reordering, reload and the denial of direct ordinary-editor or
anonymous Storage access before proceeding.
