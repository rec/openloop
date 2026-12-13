# Private Hetzner Object Storage media redirects

## Additional work beyond the prompt

None.

## Goal

`https://remite.ax.to/totm/rehearsal.mp4` asks for the password for
`totm`, then redirects the browser to a five-minute private Hetzner Object
Storage URL. The tape is downloaded from Hetzner, not `server.swirly.com`.

## Deployment

Run the deployment from this checkout:

```sh
uv run scripts/deploy.py
```

It first asks for group names and passwords. Enter a blank group name, or
`none`, when the list is complete. It then asks for the Cloudflare token. It
uses the default boto3 credentials in `~/.aws` for Hetzner, the `axto-private`
bucket, and the `nbg1` region. Passwords and credentials are never printed in
the confirmation summary. The `remite.ax.to` Virtualmin host must already
exist.

The first confirmed deployment saves the group names, passwords, Cloudflare
account ID, and token in the ignored `secrets.toml` file with mode `0600`.
Later runs read that file and proceed without prompts. Edit it to change the
accounts or token. Dry runs do not create the file.

After confirmation, it:

1. Creates or updates the unproxied Cloudflare `A` record for `remite.ax.to`.
2. Creates the bucket if needed, removes its bucket policy, and makes each
   existing object private.
3. Enables Apache CGI support if necessary and installs `boto3` in
   `/home/remite/venv`.
4. Uploads the CGI, player, and `.htaccess`, writes the server-only Hetzner
   configuration with mode `0600`, and creates `/home/remite/.htpasswd` from
   the group passwords.

The script does not touch `/home/ax/public_html/.htaccess`. It prints the
exact content that belongs there before asking for confirmation and again after
deployment. Copy that content into the existing top-level file yourself.

Use `uv run scripts/deploy.py --dry-run` or `-d` to enter and review a
configuration without making any changes.

## Access model

Each group name becomes both an Apache Basic Auth username and an Object
Storage prefix. For example, `totm` can access only `totm/` objects, while
`oderg-in-duo` can access only `oderg-in-duo/` objects. Visiting `/` shows an
index of the signed-in group's files and directories; directory links generate
further index pages, and file links use the five-minute download redirect.
Change a group password in `secrets.toml`, then run the deployment again.
Deleting a group from that file removes its Apache account on the next deployment.

The credentials used by the redirector can read the bucket. Put the bucket in
a dedicated Hetzner project if its other buckets should not share that access.
A person who knows a group password can share it; this is deliberately easy to
use, rather than individual identity authentication.

## MP3 review player

Open a group's directory and use **Listen** beside an MP3. The same link can be
shared with people who have that group's password. For example, append
`?play` to `https://remite.ax.to/totm/show.mp3`. Upload the MP3 with content
type `audio/mpeg` and no attachment disposition. The player gets a fresh
12-hour signed URL on each page load and seeks and streams directly from
Hetzner. Ordinary download links still expire after five minutes.

To adjust the jump, set `MINIMUM_SKIP_MINUTES` and
`PREFERRED_UNHEARD_MINUTES` to nonnegative whole minutes in
`/home/remite/remite_config.py` on the server after deployment. Both default
to 10. The player uses the media element's played ranges for the current page
session. Thumbs-down and Randomize both jump, while thumbs-up plays a short
animation and leaves playback alone.

Before enabling feedback, edit the **remite HTTPS virtual host** in Virtualmin.
For each applicable `CustomLog` directive, retain its existing path and
format and exclude the exact feedback request. For example:

```apache
CustomLog /path/to/existing/access.log combined "expr=%{THE_REQUEST} !~ m#^POST /feedback HTTP/#"
```

Apply the same exclusion to any applicable `GlobalLog`, or equivalent
logging rule, and replace any unconditional `TransferLog` for this host.
Check any proxy or request audit logs ahead of Apache as well. Test the
exclusion before enabling writes. Then add this setting inside the same
HTTPS virtual host:

```apache
SetEnv REMITE_FEEDBACK_NO_ACCESS_LOG 1
```

Validate with `apachectl configtest` before reloading Apache. The CGI refuses
feedback writes while the setting is absent. After enabling, use the buttons
and check that the feedback log receives the events and the access logs
contain no corresponding POST entries. Apache's `CustomLog` exclusion
belongs in the virtual host configuration, outside `.htaccess`.

The CGI user creates `/home/remite/playback-feedback.jsonl` with mode
`0600`. Vote lines contain `action` (`like`, `dislike`, or `skip`) and
`position_seconds`, measured before any jump. New lines also include a
server-generated UTC `timestamp`. The file is shared by
the player links. For a meaningful review of a single show, circulate that
show's link during the review. No recording ID is added to the events.

## Public player feedback on ax.to

`scripts/mp3.py` uploads a public player and a per-show `feedback.cgi`.
The audio comes directly from Hetzner. In the **ax.to HTTPS virtual host**,
enable CGI and allow the project's `.htaccess` directives. Create
`/home/ax/playback-feedback` outside the web root with mode `0700` and owner
`ax`. Run the CGI as `ax` so it can write there.

In every applicable access log directive for ax.to, preserve the current
log path and format and exclude feedback POSTs. For example:

```apache
CustomLog /path/to/existing/access.log combined "expr=%{THE_REQUEST} !~ m#^POST /loop/[a-z0-9]+(-[a-z0-9]+)*/feedback[.]cgi HTTP/#"
```

Apply the exclusion to any applicable `GlobalLog`, unconditional
`TransferLog`, proxy or audit logs as described for remite above. Once you've
confirmed that a POST to a show's endpoint is absent from those logs, add
the following to the ax.to HTTPS virtual host, validate the Apache config,
and reload:

```apache
SetEnvIfExpr "%{THE_REQUEST} =~ m#^POST /loop/[a-z0-9]+(-[a-z0-9]+)*/feedback[.]cgi HTTP/#" REDIRECT_STATUS=AX_FEEDBACK_NO_ACCESS_LOG
```

Apache suEXEC passes this server-set variable to the CGI. Feedback writes
are disabled without that value. Use the player buttons to
confirm that the vote lines in `/home/ax/playback-feedback/<show-name>.jsonl`
contain only the action, playback position, and UTC timestamp for new votes,
and that no corresponding
POST is present in the access logs.

The public player makes one GET to its show's feedback endpoint when it opens
to draw saved thumbs-up and thumbs-down marks. The response includes the
action, playback position, and UTC timestamp when available. The log file
itself stays outside the web root.

The public player also sends a `play` event with the starting playback
position and a `stop` event with the ending position and `played_seconds`.
The duration counts playback time and excludes buffering and seeks.
These requests use the same access-log exclusion as votes and carry no
listener identifier. Closing a tab uses the browser's best-effort delivery.
The server adds a UTC `timestamp` when it saves each event. Older records
have no timestamp. The listening report counts both without changing its output.

The browser queues Stops and listening checkpoints locally and retries
unacknowledged events when the same player opens again or the connection
comes back. Each random receipt belongs to one event. The server writes
each receipt once, and receipts stay out of the public vote feed.

A checkpoint reports additional listening time after every 10 seconds of
playback or when the page becomes hidden. It contains no playback position.
Switching tabs keeps the audio playing. A Stop reports both the full duration
and the portion not already included in checkpoints. The report uses the full
duration for per-stop statistics and counts only the additional time toward
the total. It still counts older Stop records that have only a full duration.

At the end of the audio the player records a Stop with `completed_pass: true`
and automatically restarts from the beginning. Its duration is the time
actually played since the last start or loop, which can be shorter than the
show. The report includes that duration in its existing Stop totals. An
automatic restart does not add a Play click.
