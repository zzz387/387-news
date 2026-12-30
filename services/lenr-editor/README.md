# LENR editor deployment

GitHub Pages serves the UI. A Cloudflare Worker on the same origin handles intake and private administration. D1 stores proposals, drafts, operation status and private audit events. The canonical publication table remains on the existing `lenr-data` branch. The existing LENR collection workflow processes commands under its existing concurrency group, and pushes without force. A conflicting push is retried by the existing watchdog or when the Worker lease expires. Manual edits also compare the previous field fingerprint.

There is no standalone public publish endpoint. The public endpoint stores a bounded proposal and verifies the link against the live manifest. The default is moderated. The admin path requires a signed Cloudflare Access assertion whose issuer, audience and e-mail are checked by the Worker. Only the authenticated internal bridge can read write requests or acknowledge them. No service credentials are embedded in Pages. The Worker never fetches a submitted URL. Metadata collection runs in Actions through the existing pinned-address HTTPS client with robots and redirect checks.

## One-time setup by the owner

1. In the Cloudflare dashboard, confirm that the DNS zone for `387.su` already uses Cloudflare and that the Pages hostname supports a Worker route. If it does not, choose a same-origin gateway with the domain owner before changing any DNS. This repository does not change DNS.
2. In Zero Trust → Access → Applications, create a self-hosted application for `387.su/api/lenr/admin/*`. Allow only the editorial administrator e-mail addresses and select an existing identity provider. Record the issuer such as `https://<team>.cloudflareaccess.com` and the application's Audience tag. Preserve separate paths for `suggest` and `bridge`. The bridge is authenticated by its separate secret.
3. In a Cloudflare-authorized session, open this directory and run `npx wrangler d1 create 387-lenr-editor`. Add the returned database ID and the following binding to a private deployment copy of `wrangler.toml`, then run `npx wrangler d1 execute 387-lenr-editor --remote --file=schema.sql`.

   ```toml
   [[d1_databases]]
   binding = "DB"
   database_name = "387-lenr-editor"
   database_id = "<D1 database ID>"

   [[routes]]
   pattern = "387.su/api/lenr/*"
   zone_name = "387.su"

   [vars]
   ACCESS_ISSUER = "https://<team>.cloudflareaccess.com"
   ACCESS_AUDIENCE = "<Access Application Audience tag>"
   ADMIN_EMAILS = "editor@example.org"
   ```

4. Generate a random shared secret of at least 32 characters. Store it as Worker secret `BRIDGE_SECRET` and as repository Actions secret `LENR_EDITOR_BRIDGE_SECRET`. Set repository Actions variable `LENR_EDITOR_BRIDGE` to `https://387.su/api/lenr/bridge`. This variable contains only the endpoint.
5. Create a GitHub fine-grained token scoped to `zzz387/387-news` with repository **Actions → Read and write** and mandatory metadata access. Avoid Contents write permissions. Store it as Worker secret `GH_DISPATCH_TOKEN`. Set the Worker secrets with `npx wrangler secret put` and deploy with `npx wrangler deploy`. Keep the account on the free plans and rotate the token before expiry.
6. Confirm that `https://387.su/adm/#lenr-editor` opens after Access authentication and that a public submission creates only a D1 proposal. Verify the first real editorial write against the corresponding public manifest receipt.

The Worker asks Actions to run the existing `lenr-monitor.yml` workflow with `manual_editor=true` and `publish_only=true`. No global monitoring cycle is triggered for that request. A five-minute queue scheduler repairs failed or canceled dispatches. For operators already authorized in GitHub, a single batch can also be requested with:

```sh
gh workflow run lenr-monitor.yml --repo zzz387/387-news --ref main \
  -f manual_editor=true -f publish_only=true
```

## Translation

An unavailable translator leaves a persistent request. The operator can save and publish the card independently. When both existing free-plan controls `LENR_GEMINI_ENABLED` and `LENR_GEMINI_FREE_PLAN_VERIFIED` are true, the existing protected newspaper slot can process pending manual previews. It still verifies the free daily cap, approved model and reserved newspaper budget. It returns previews to D1, applies a one-day retry interval after a failed provider attempt, and never directly writes translated text to a publication. Accepting a preview requires a separate save. Keep both controls off until the project owner verifies the free plan and quota.

## Data handling

Private comments and field history reside in D1. A prepare acknowledgement records the before-and-after values before the Git push, so a failed acknowledger can replay the operation safely. Public release receipts contain only an operation ID and card ID. The `editor_hidden` flag preserves identifiers and duplicate detection while removing the record from the public feed and status totals. D1 backups should follow the project's editorial retention policy. The noindex diagnostics page and editor controls do not confer write access.
