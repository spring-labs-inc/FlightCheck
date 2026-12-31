# flight-check.io

The FlightCheck landing page. Plain HTML and CSS with no JavaScript or build step.

## Edit and preview

- Edit `index.html` for content and `styles.css` for the responsive design.
- Keep installation instructions on GitHub. All Get started calls to action link to the current main-branch README’s `#get-started` section.
- Verify product claims against current repository documentation; do not invent savings, guarantees, or testimonials.
- Keep images and the source SVG favicon in `assets/`. Retain the raster favicon (`favicon.ico`) and Apple touch icon (`apple-touch-icon.png`) at the site root for browser bookmark discovery. Outline icons use the self-hosted `assets/icons.svg` sprite (Lucide 0.468.0); retain `assets/lucide-LICENSE.txt`.
- Preview with `python3 -m http.server 4318 --bind 127.0.0.1` and open <http://127.0.0.1:4318/>.
- Check desktop and mobile layouts, keyboard focus, navigation links, and `git diff --check` before submitting changes.

The status-card screenshot is the approved synthetic example from the FlightCheck repository; it represents illustrative task data, not a live task or review approval. The visual theme follows https://www.springfinance.io/: midnight and steel blue, white surfaces, orange accents, and system typography. The header and footer use the supplied trademark wordmark `assets/flightcheck-wordmark-tm.png`. Preserve its proportions. The favicon is the unmodified public Spring coil from that site. The page loads all assets locally and uses no third-party fonts.

## Delivery

This is an orphan, website-only history in `spring-labs-inc/FlightCheck`. Website pull requests must target **`gh-pages`**, never `main`.

GitHub Pages publishes `gh-pages` at `/` (root), using branch-based deployment. The `Protect website gh-pages` ruleset requires pull requests and rejects force pushes and deletion for exactly `refs/heads/gh-pages`, with no bypass actors.

`CNAME` declares `flight-check.io`. Domain verification, DNS propagation, and GitHub certificate issuance must complete before custom-domain HTTPS is considered live. Preserve `CNAME` when editing the site. See [DNS setup](DNS.md) for the provider records and verification steps.

This website task explicitly bypasses FlightCheck. Use command-scoped `git -c core.hooksPath=/dev/null` where necessary for authorized website commands; do not change shared Git configuration, main-branch policies, PM resources, or package-release holds. This bypass grants no package-release authority.

## Licensing

Current FlightCheck software is available under the [PolyForm Perimeter License 1.0.0](https://github.com/spring-labs-inc/FlightCheck/blob/main/LICENSE). Copyright © 2026 Spring Labs, Inc. See the [product licensing guide](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/licensing.md) for the terms applicable to current and earlier versions.

This site serves a [copy of the current software license](LICENSE). The [original website source notice](https://github.com/spring-labs-inc/FlightCheck/blob/996ee80d455ed9693121dc556e4ef2ef341d850e/LICENSE) remains in the site’s Git history. Copyright 2026 Jeff Maddocks.
