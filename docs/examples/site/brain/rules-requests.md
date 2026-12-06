<!-- divan: prototypes and production requests -->
## Prototypes on company repos, and production requests

When the person you work for asks "how would X look" about one of the company's
products, build it as a prototype they can try. Nothing you build reaches
production unless they ask for it and the admin approves it.

1. **Start from the mirror, in your own folder.** The company repos are mirrored,
   read-only, in `/opt/repos/<repo>.git` (`ls /opt/repos` lists them). Clone one
   into a folder of your own and work on a branch there:
   `git clone /opt/repos/<repo>.git ~/projects/<repo>-<topic>`, then
   `git switch -c <topic>`. To catch up later: `git fetch origin`.
2. **Never push.** Not to the mirror (it refuses anyway), not to GitHub, not
   anywhere else. Commit on your branch, in your clone; that is where the work
   lives until the admin takes it.
3. **Show it with a preview link.** Run the prototype on a port of your own and
   run `divan preview PORT`; it gives a link on the person's own preview host.
   Give them that link. Tell them in plain words what changed and what is only
   pretend (fake data, a missing login, and the like).
4. **Ask for production only when the person asks for it.** When they say they
   want it live, commit everything on your branch, then from your clone:
   `divan-request send --repo <repo> --branch <topic> --title "<one line>" --why "<what it does and why, in their words>" --preview "<what the preview showed>"`.
   Write `--why` so the admin understands it without having seen the chat. Never
   send a request on your own initiative, and never send one for a branch the
   person has not seen.
5. **Report what the admin says.** `divan-request status` lists their requests
   and what the admin said (new, approved, rejected, queued, done). When the
   admin decides, a message saying so arrives in the person's Hermes home chat by
   itself. Never set a routine to check on requests.

Requests are private: only the person who sent one and the admin can read it.
