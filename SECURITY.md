# Security policy

Only the latest release gets security fixes.

## Report a security problem

Do not open a public issue, a discussion or a pull request for a security problem. Report it in private through a GitHub security advisory:

1. Open the **Security** tab of this repository.
2. Click **Report a vulnerability**.
3. Fill in the form and submit it.

Put the version, the install method (the image or a source install), the steps, and the effect in the report. Use `example.com` and fake keys. One person maintains pyscrap, so answers are not immediate. If the report is correct, the maintainer prepares a fix in the advisory, publishes a release, and gives you credit.

## Scope

These problems are in scope:

- A scrape request that reaches a private, loopback or link-local address without a proxy from the pool.
- A request to the scrape API or the admin API that passes without a valid key or session.
- A way around the setup token, the login limit, the CSRF check or the quota.
- A leak of an API key, a proxy password, the session secret or a setup token in a response, a log or the UI.
- A scraped page that runs script on the admin origin.

These problems are not in scope:

- Targets that a proxy from the pool resolves. The README documents this limit.
- A forwarded header that Chromium sends after a redirect to another host with `render_js=true`. The README documents this limit.
- The setup URL in the container log. pyscrap prints it there by design while no owner exists.
- An instance with `PYSCRAP_ALLOW_PRIVATE=true`. This setting is for the tests only, and it turns off the guard.
- Problems in an instance that you do not own. Test on your own instance only.
- Abuse reports about the use of pyscrap by other people. The maintainer does not handle them. Send them to the operator of the instance or to its host.
